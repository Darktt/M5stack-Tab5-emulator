#pragma once
#include <cstdlib>
#include <cstdio>
#include <thread>
#include <chrono>
#include <cstdint>
#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define TFT_BLACK 0
#define TFT_WHITE 65535
#define TFT_RED 63488
#define TFT_GREEN 2016
#define TFT_BLUE 31
inline void delay(unsigned ms){std::this_thread::sleep_for(std::chrono::milliseconds(ms));}
inline unsigned long millis(){using namespace std::chrono;static auto t=steady_clock::now();return duration_cast<milliseconds>(steady_clock::now()-t).count();}
struct Screen {
 int width(){return 1280;} int height(){return 720;}
 void fillScreen(unsigned c){printf("@b %u\n",c);}
 void fillRect(int x,int y,int w,int h,unsigned c){printf("@r %d %d %d %d %u\n",x,y,w,h,c);}
 void fillCircle(int x,int y,int r,unsigned c){printf("@c %d %d %d %u\n",x,y,r,c);}
 void drawString(const char*s,int x,int y){printf("@t %d %d %s\n",x,y,s);}
};
#define INPUT_PULLUP 2
#define INPUT_PULLDOWN 3
inline int level[55]={},mode[55]={};
inline void pinMode(int p,int m){if(unsigned(p)<55)mode[p]=m;}
inline void digitalWrite(int p,int v){
 if(unsigned(p)<55){level[p]=!!v;printf("@p %d %d\n",p,!!v);}
}
inline int digitalRead(int p){
 if(unsigned(p)>=55)return 0;
 if(mode[p]==OUTPUT)return level[p];
 int v=-1;
 if(auto f=fopen("pins","r")){
  for(int i=0;i<9+p;i++)fscanf(f,"%*s");
  fscanf(f,"%d",&v);fclose(f);
 }
 return v<0?mode[p]==INPUT_PULLUP:v;
}
namespace m5 {
struct Touch_Class{
 struct touch_detail_t{
  int x=0,y=0;bool down=false,previous=false;
  bool isPressed()const{return down;}
  bool wasPressed()const{return down&&!previous;}
  bool wasReleased()const{return !down&&previous;}
  bool isReleased()const{return !down;}
 } point,empty;
 int getCount()const{return point.down;}
 const touch_detail_t& getDetail(size_t i=0)const{return i?empty:point;}
};
struct IMU_Class{
 struct axis {float x,y,z;};
 struct imu_data_t {axis accel,gyro;};
 imu_data_t data={{0,0,1},{0,0,0}};
 bool isEnabled(){return true;}
 int update(){
  auto &a=data.accel,&g=data.gyro;
  if(auto f=fopen("pins","r")){
   int n=fscanf(f,"%*d %*d %*d %f %f %f %f %f %f",&a.x,&a.y,&a.z,&g.x,&g.y,&g.z);
   fclose(f);return n==6?3:0;
  }return 0;
 }
 const imu_data_t& getImuData(){return data;}
 bool getAccel(float*x,float*y,float*z){bool ok=update();auto a=data.accel;*x=a.x;*y=a.y;*z=a.z;return ok;}
 bool getGyro(float*x,float*y,float*z){bool ok=update();auto g=data.gyro;*x=g.x;*y=g.y;*z=g.z;return ok;}
};
}
struct Board{
 Screen Display;
 m5::Touch_Class Touch;
 m5::IMU_Class Imu;
 struct config_t{};
 config_t config(){return {};}
 void begin(config_t={}){Imu.update();}
 void update(){
  auto &t=Touch.point;t.previous=t.down;
  if(auto f=fopen("pins","r")){
   int d=0;if(fscanf(f,"%d %d %d",&d,&t.x,&t.y)==3)t.down=d;
   fclose(f);
  }
 }
} inline M5;
