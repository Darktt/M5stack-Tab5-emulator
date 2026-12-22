_levels={}
class Pin:
 IN=0
 OUT=1
 PULL_UP=2
 PULL_DOWN=3
 def __init__(self,id,mode=0,pull=None,*,value=None):
  if not 0<=id<=54: raise ValueError('GPIO 0-54')
  self.n=id
  self.mode=mode
  self.pull=pull
  if value is not None:self.value(value)
 def value(self,v=None):
  if v is not None:
   _levels[self.n]=int(bool(v))
   print('@p',self.n,_levels[self.n])
  elif self.mode==self.OUT:return _levels.get(self.n,0)
  else:
   with open('pins') as f: n=int(f.read().split()[9+self.n])
   return int(self.pull==self.PULL_UP) if n<0 else n
 __call__=value
 def on(self):self.value(1)
 def off(self):self.value(0)
