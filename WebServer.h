#pragma once
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <map>
#include <functional>
#include <string>
#include <utility>
using String = std::string;
enum HTTPMethod { HTTP_ANY, HTTP_GET, HTTP_POST };

// The host transports one request at a time. The sketch owns all routes.
class WebServer {
    using Handler = std::function<void()>;
    std::map<std::pair<String, HTTPMethod>,Handler> routes;
    std::map<String,String> args;
    Handler missing;
    String path, requestId;
    HTTPMethod verb = HTTP_ANY;
    bool sent=false;
public:
    explicit WebServer(int port=80) { (void)port; }
    void on(const String &uri, HTTPMethod m, Handler fn) { routes[{uri,m}] = fn; }
    void on(const String &uri, Handler fn) { on(uri, HTTP_ANY, fn); }
    void onNotFound(Handler fn) { missing=fn; }
    void begin() { std::puts("@web"); std::fflush(stdout); }
    bool hasArg(const String &name) const { return args.count(name); }
    String arg(const String &name) const { auto it=args.find(name);return it==args.end()?"":it->second; }
    HTTPMethod method() const {return verb;}
    String uri() const {return path;}
    void send(int code,const String &type="text/plain",const String &body="") {
        if(sent) return;
        std::ofstream f("response-"+requestId+".tmp",std::ios::binary);
        f<<code<<"\n"<<type<<"\n"<<body;
        f.close();
        if(f) std::rename(("response-"+requestId+".tmp").c_str(),("response-"+requestId).c_str());
        sent=true;
    }
    void handleClient() {
        std::ifstream f("app-request",std::ios::binary);
        if(!f)return;
        String id,method,name,value;
        if(!std::getline(f,id)||id==requestId||!std::getline(f,method)||!std::getline(f,path))return;
        requestId=id;
        verb=method=="GET"?HTTP_GET:HTTP_POST;
        args.clear();
        while(std::getline(f,name)&&std::getline(f,value))args[name]=value;
        f.close();
        std::remove("app-request");
        sent=false;
        auto it=routes.find({path,verb});
        if(it==routes.end())it=routes.find({path,HTTP_ANY});
        if(it!=routes.end())it->second();
        else if(missing)missing();
        else send(404,"text/plain","Not found");
        if(!sent)send(500,"text/plain","No response");
    }
};
