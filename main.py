import machine
from machine import Pin, Timer
#from typing import Literal
#from dataclasses import dataclass
import time


try:
   from enum import Enum
except ImportError:
   Enum = object

PIN_LED = Pin('LED', Pin.OUT)
PIN_WPM_10X = Pin(Pin.board.GP14, Pin.IN, pull=Pin.PULL_DOWN)
PIN_KEY_OUT = Pin(Pin.board.GP15, Pin.OUT) # 20
PIN_DIT_IN = Pin(Pin.board.GP16, Pin.IN, pull=Pin.PULL_UP) # 21, tip/left/orangered
PIN_DAH_IN = Pin(Pin.board.GP17, Pin.IN, pull=Pin.PULL_UP) # 22, ring/right/white

ADC_WPM = machine.ADC(Pin.board.GP26)

# -

#type DitDah = Literal['.'] | Literal['-']
class Sym(str):
   DIT: 'Sym'
   DAH: 'Sym'

Sym.DIT = Sym('.')
Sym.DAH = Sym('-')

#type HighLow = bool

# -

class Mode(str):
#   OR: 'Mode'
#   XOR: 'Mode'
   IAMBIC_A: 'Mode'
   IAMBIC_B: 'Mode'
   ULTIMATIC: 'Mode'

#Mode.OR = Mode('OR')
#Mode.XOR = Mode('XOR')
Mode.IAMBIC_A = Mode('IAMBIC_A')
Mode.IAMBIC_B = Mode('IAMBIC_B')
Mode.ULTIMATIC = Mode('ULTIMATIC')

# -

MODE_BY_PIN: dict[Pin|None,Mode] = {
   Pin(Pin.board.GP1, Pin.IN, pull=Pin.PULL_DOWN): Mode.IAMBIC_A ,
   Pin(Pin.board.GP2, Pin.IN, pull=Pin.PULL_DOWN): Mode.IAMBIC_B ,
#   Pin(Pin.board.GP4, Pin.IN, pull=Pin.PULL_DOWN): Mode.OR       ,
#   Pin(Pin.board.GP5, Pin.IN, pull=Pin.PULL_DOWN): Mode.XOR      ,
   None                                          : Mode.ULTIMATIC,
}

# -

def lerp(min, max, ratio):
   return min + ratio * (max - min)

WPM_PARIS_POT_MIN = 2
WPM_PARIS_POT_MAX = 20

FORCE_ADC_12BIT = False

def poll_wpm_paris() -> float:
   wpm_raw = ADC_WPM.read_u16()
   if FORCE_ADC_12BIT:
      wpm_12bit = wpm_raw & ~0b1111 # It's a 12bit ADC, so act like it!
      wpm_16bit = wpm_12bit | (wpm_12bit >> 12)
   else:
      wpm_16bit = wpm_raw
   wpm_ratio = wpm_16bit / 0xffff
   wpm = lerp(WPM_PARIS_POT_MIN, WPM_PARIS_POT_MAX, wpm_ratio)
   wpm_scale = PIN_WPM_10X() * 10
   wpm *= wpm_scale
   return wpm

# -

def poll_mode() -> Mode:
   for pin,mode in MODE_BY_PIN.items():
      if pin and pin():
         return mode
   return MODE_BY_PIN[None]

# -

class Config():
   wpm_paris: float
   mode: Mode

   def __init__(self):
      self.wpm_paris = poll_wpm_paris()
      self.mode = poll_mode()

# -

#@dataclass
class Globals():
   sym_queue: list[Sym] = []
   output_sym: Sym|None = None
   output_queue: list[bool] = []
   output_clock: Timer|None = None
   config: Config = Config()

G = Globals()

# -

def make_timer(id:int=-1, *args, **kwargs) -> Timer:
   t = Timer(id)
   t.init(*args, **kwargs)
   return t

# -

def refresh_config(_timer: Timer) -> None:
   G.config = Config()

make_timer(mode=Timer.PERIODIC, period=1000, callback=refresh_config)

# -

BOOT_TIME_T = time.time()

def log(*args):
   s_since_boot = time.time() - BOOT_TIME_T
   ms = int(s_since_boot * 1000)
   args = [f'[{ms}ms]'] + list(args)
   s = ' '.join(args)
   print(s)

# -

def next_sym() -> Sym|None:
   if not G.sym_queue:
      dit = not PIN_DIT_IN()
      dah = not PIN_DAH_IN()
      if dit and dah:
         assert G.output_sym
         DIT_IFF_DAH = {
            Sym.DIT: Sym.DAH,
            Sym.DAH: Sym.DIT,
         }
         held = DIT_IFF_DAH[G.output_sym]
      elif dit:
         held = Sym.DIT
      elif dah:
         held = Sym.DAH
      else:
         return None
      G.sym_queue.append(held)

   if G.sym_queue:
      return G.sym_queue.pop(0)

# -

def next_val() -> bool|None:
   if not G.output_queue:
      G.output_sym = next_sym()
      if G.output_sym != None:
         high_len = {
            Sym.DIT: 1,
            Sym.DAH: 3,
         }[G.output_sym]
         vals = [True for _ in range(high_len)] + [False]
         G.output_queue += vals

   if G.output_queue:
      return G.output_queue.pop(0)

# -

DEFAULT_WPM_PARIS = 20

def output_val_period_ms(wpm_paris: float|None = None) -> int:
   if wpm_paris == None:
      wpm_paris = DEFAULT_WPM_PARIS

   UNITS_PER_PARIS_WORD = 50
   SEC_PER_MIN = 60
   units_per_sec = UNITS_PER_PARIS_WORD * wpm_paris / SEC_PER_MIN
   MS_PER_S = 1000
   ms_per_unit = int(MS_PER_S / units_per_sec)
   return ms_per_unit

# -

def output_clock_tick(_timer: Timer|None) -> None:
   val = next_val()
   if val == None and G.output_clock:
      log('Disarming output_clock.')
      G.output_clock.deinit()
      G.output_clock = None
      return

   PIN_KEY_OUT(val)
   PIN_LED(val)
   log(f'PIN_KEY_OUT({val})')


# -

DEBOUNCE_MS = 100
IN_DEBOUNCE: set[Pin] = set()

def on_falling(pin: Pin) -> None:
   key = {
      PIN_DIT_IN: Sym.DIT,
      PIN_DAH_IN: Sym.DAH,
   }[pin]

   # -
   # Debounce

   if pin in IN_DEBOUNCE:
      return

   log(f'IN_DEBOUNCE.add("{key}")')
   IN_DEBOUNCE.add(pin)
   def disarm_debounce(_timer: Timer) -> None:
      log(f'IN_DEBOUNCE.remove("{key}")')
      IN_DEBOUNCE.remove(pin)

   t = Timer(-1)
   t.init(mode=Timer.ONE_SHOT, period=DEBOUNCE_MS, callback=disarm_debounce)

   # -
   # Falling

   log(f'on_falling(key="{key}")')

   if G.config.mode == Mode.IAMBIC_A:
      if key not in G.sym_queue:
         G.sym_queue.append(key)
      pass
   elif G.config.mode == Mode.IAMBIC_B:
      pass
   elif G.config.mode == Mode.ULTIMATIC:
      pass
   else:
      assert False



   if not G.output_clock:
      wpm_paris = G.config.wpm_paris
      log(f'Arming output_clock: {wpm_paris} wpm PARIS')
      val_period_ms = output_val_period_ms(wpm_paris)
      G.output_clock = Timer(-1)
      G.output_clock.init(mode=Timer.PERIODIC, period=val_period_ms,
                          callback=output_clock_tick)
      output_clock_tick(G.output_clock) # But also tick immediately!


# -
# print(dir(machine))
# print(dir(machine.Pin))
# print(dir(machine.Timer))

PIN_DIT_IN.irq(trigger=Pin.IRQ_FALLING, handler=on_falling)
PIN_DAH_IN.irq(trigger=Pin.IRQ_FALLING, handler=on_falling)

while True:
   try:
      log("sleep()...")
      #machine.lightsleep(1000)
      time.sleep(3.0)
      #log(f'<wake>')
   except KeyboardInterrupt:
      break

log("<exit>")
