class Screen:
 def width(self): return 1280
 def height(self): return 720
 def fillScreen(self,c): print('@b',c)
 def fillRect(self,x,y,w,h,c): print('@r',x,y,w,h,c)
 def fillCircle(self,x,y,r,c): print('@c',x,y,r,c)
 def drawString(self,s,x,y): print('@t',x,y,s)
Lcd=Display=Screen()
def _read():
 with open('pins') as f: return f.read().split()
class _Touch:
 def getCount(self): return self.d
 def getX(self): return self.x
 def getY(self): return self.y
class _Imu:
 def isEnabled(self): return True
 def getAccel(self): return tuple(map(float,_read()[3:6]))
 def getGyro(self): return tuple(map(float,_read()[6:9]))
Touch=_Touch()
Imu=_Imu()
def update():
 Touch.d,Touch.x,Touch.y=map(int,_read()[:3])
def begin(): update()
begin()
