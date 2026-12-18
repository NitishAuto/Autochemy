// Orthographic CPU renderer for signed TURBOMOLE grids. Build with
// g++ -O3 -std=c++17 -fPIC -shared turbomole_surface.cpp -o turbomole_surface.so
#include <vector>
#include <algorithm>
#include <cmath>
#include <cstdint>

#ifdef _WIN32
#define AUTOCHEMY_EXPORT __declspec(dllexport)
#else
#define AUTOCHEMY_EXPORT
#endif
using namespace std;
struct V {
    float x,y,z;
    V operator+(V b)const{return {x+b.x,y+b.y,z+b.z};}
    V operator-(V b)const{return {x-b.x,y-b.y,z-b.z};}
    V operator*(float f)const{return {x*f,y*f,z*f};}
    float dot(V b)const{return x*b.x+y*b.y+z*b.z;}
    V unit()const{return *this*(1.f/sqrtf(max(1.e-18f,dot(*this))));}
};
struct Vertex {V pos,normal;};
struct Face {int a,b,c; V color;};
struct Mesh {vector<Vertex> vertices; vector<Face> faces;};
// Surface nets: average the isovalue intersections of each active grid cell.
// Each crossing edge joins four neighboring cells into a quad.
extern "C" AUTOCHEMY_EXPORT Mesh* surface(const float* g,int nx,int ny,int nz,const float* bounds,float iso){
    if(nx<2||ny<2||nz<2||int64_t(nx)*ny*nz>64000000)return nullptr;
    auto mesh=new Mesh;
    try{
        int d[]={1,nx,nx*ny};
        V origin={bounds[0],bounds[2],bounds[4]};
        float step[]={(bounds[1]-bounds[0])/(nx-1),(bounds[3]-bounds[2])/(ny-1),(bounds[5]-bounds[4])/(nz-1)};
        vector<int> ids(nx*ny*nz,-1);
        for(int sign:{-1,1}){
            fill(ids.begin(),ids.end(),-1);
            V color=sign>0?V{38,118,225}:V{236,69,79};
            for(int z=0;z<nz-1;z++)for(int y=0;y<ny-1;y++)for(int x=0;x<nx-1;x++){
                int k=x+nx*(y+ny*z),mask=0;
                float f[8];
                for(int j=0;j<8;j++){
                    f[j]=sign*g[k+(j&1)+((j&2)?nx:0)+((j&4)?nx*ny:0)]-iso;
                    if(f[j]>0)mask|=1<<j;
                }
                if(mask==0||mask==255)continue;
                float sum[3]={},grad[3]={}; int count=0;
                for(int axis=0;axis<3;axis++)for(int j=0;j<8;j++){
                    int bit=1<<axis;
                    if(j&bit)continue;
                    float a=f[j],b=f[j|bit];
                    grad[axis]+=(a-b)/step[axis];
                    if((a>0)==(b>0))continue;
                    count++;
                    for(int t=0;t<3;t++)sum[t]+=(j>>t)&1;
                    sum[axis]+=a/(a-b);
                }
                int id=mesh->vertices.size();
                if(id>3000000){delete mesh;return nullptr;}
                ids[k]=id;
                V p={(x+sum[0]/count)*step[0],(y+sum[1]/count)*step[1],(z+sum[2]/count)*step[2]};
                mesh->vertices.push_back({origin+p,V{grad[0],grad[1],grad[2]}.unit()});
                int xyz[]={x,y,z};
                for(int t=0;t<3;t++){
                    int u=(t+1)%3,v=(t+2)%3;
                    if(!xyz[u]||!xyz[v]||(f[0]>0)==(f[1<<t]>0))continue;
                    int a=ids[k-d[u]],b=ids[k-d[u]-d[v]],c=ids[k-d[v]];
                    if(min({a,b,c})<0)continue;
                    mesh->faces.push_back({id,a,b,color});
                    mesh->faces.push_back({id,b,c,color});
                }
            }
        }
        if(mesh->faces.empty()){delete mesh;return nullptr;}
        return mesh;
    }catch(...){delete mesh;return nullptr;}
}
extern "C" AUTOCHEMY_EXPORT void drop_surface(Mesh* mesh){delete mesh;}
struct Pixel{float z=-1.e10f; V color={255,255,255};};
static V shade(V col,V n){
    float lambert=max(0.f,n.dot({-.36f,.56f,.74f}));
    float h=max(0.f,n.dot({-.19f,.30f,.93f}));
    h*=h;h*=h;h*=h;h*=h;h*=h;
    return col*(.52f+.49f*lambert)+V{1,1,1}*(75*h);
}
// Soft key, cool bounce, and a small white highlight for ball-and-stick geometry.
// The signed orbital surface retains its own lighting and opacity.
static V material(V color,V n){
    float key=max(0.f,n.dot({-.42f,.52f,.74f}));
    float fill=max(0.f,n.dot({.76f,-.35f,.48f}));
    float gloss=max(0.f,n.dot({-.255f,.31f,.916f}));
    gloss*=gloss;gloss*=gloss;gloss*=gloss;gloss*=gloss;gloss*=gloss;
    float rim=1.f-max(0.f,n.z);
    float light=(.56f+.55f*key+.18f*fill)*(1.f-.36f*rim*rim);
    return color*light+V{1,1,1}*(108*gloss)+V{10,15,21}*(fill*rim);
}
static void geometry(vector<Pixel>& pixels,int w,int h,const vector<V>& pos,
                     const float* atoms,const int* bonds,int nb,float scale,bool projected){
    auto capsule=[&](V a,V b,float r,V col,V other){
        if(!(r>0))return;
        V d=b-a; float norm=max(1.e-8f,d.x*d.x+d.y*d.y);
        int x0=max(0,int(min(a.x,b.x)-r)),x1=min(w-1,int(max(a.x,b.x)+r));
        int y0=max(0,int(min(a.y,b.y)-r)),y1=min(h-1,int(max(a.y,b.y)+r));
        for(int y=y0;y<=y1;y++)for(int x=x0;x<=x1;x++){
            float t=clamp(((x-a.x)*d.x+(y-a.y)*d.y)/norm,0.f,1.f);
            V p=a+d*t;float dx=x-p.x,dy=p.y-y,z2=r*r-dx*dx-dy*dy;
            if(z2<0)continue;
            float z=sqrtf(z2);Pixel& px=pixels[y*w+x];
            if(p.z+z>px.z)px={p.z+z,material(t<.5f?col:other,V{dx,dy,z}*(1.f/r))};
        }
    };
    auto color=[&](int i){auto a=atoms+7*i;return V{a[4],a[5],a[6]};};
    for(size_t i=0;i<pos.size();i++)
        capsule(pos[i],pos[i],atoms[7*i+3]*(projected?1.f:scale),color(i),color(i));
    for(int k=0;k<nb;k++){
        auto edge=bonds+k*(projected?3:2);
        int i=edge[0],j=edge[1],order=projected?clamp(edge[2],1,3):1;
        if(i<0||j<0||i>=int(pos.size())||j>=int(pos.size()))continue;
        V a=pos[i],b=pos[j],d=b-a;
        float radius=projected?scale:.106f*scale;
        if(order>1)radius*=order==2?.63f:.49f;
        V offset=V{-d.y,d.x,0}.unit()*(2.55f*radius);
        for(int q=0;q<order;q++){
            V delta=offset*(q-.5f*(order-1));
            capsule(a+delta,b+delta,radius,color(i)*.83f+V{24,25,27},color(j)*.83f+V{24,25,27});
        }
    }
}
extern "C" AUTOCHEMY_EXPORT int molecule(const float* atoms,int na,const int* bonds,int nb,float radius,
                        int w,int h,const uint8_t* bg,uint8_t* output){
    if(w<1||h<1||w>6000||h>6000||int64_t(w)*h>12000000)return 0;
    try{
        vector<Pixel> pixels(w*h);
        vector<V> pos;
        for(int i=0;i<na;i++){
            const float* a=atoms+7*i;
            for(int j=0;j<4;j++)if(!isfinite(a[j])||fabs(a[j])>1.e7f)return 0;
            pos.push_back({a[0],a[1],a[2]});
        }
        geometry(pixels,w,h,pos,atoms,bonds,nb,radius,true);
        for(auto& px:pixels){
            if(px.z<-1.e9f){for(int i=0;i<3;i++)*output++=bg[i];}
            else for(float x:{px.color.x,px.color.y,px.color.z})*output++=uint8_t(clamp(x,0.f,255.f));
        }
        return 1;
    }catch(...){return 0;}
}
extern "C" AUTOCHEMY_EXPORT int paint(const Mesh* m,const float* atoms,int na,const int* bonds,int nb,const float* rot,
                    const float* center,float scale,int w,int h,float alpha,uint8_t* output){
    if(!m||w<1||h<1||w>3000||h>3000)return 0;
    try{
        vector<Pixel> pixels(w*h);
        auto rotate=[&](V a){return V{rot[0]*a.x+rot[1]*a.y+rot[2]*a.z,rot[3]*a.x+rot[4]*a.y+rot[5]*a.z,rot[6]*a.x+rot[7]*a.y+rot[8]*a.z};};
        auto project=[&](V a){V p=rotate(a-V{center[0],center[1],center[2]})*scale;return V{w*.5f+p.x,h*.5f-p.y,p.z};};
        vector<V> pos;
        for(int i=0;i<na;i++){
            auto a=atoms+7*i;
            pos.push_back(project({a[0],a[1],a[2]}));
        }
        geometry(pixels,w,h,pos,atoms,bonds,nb,scale,false);
        vector<Vertex> verts;verts.reserve(m->vertices.size());
        for(auto v:m->vertices)verts.push_back({project(v.pos),rotate(v.normal)});
        vector<Pixel> layer(w*h);
        for(auto f:m->faces){
            auto a=verts[f.a],b=verts[f.b],c=verts[f.c];
            V p=a.pos,u=b.pos-p,v=c.pos-p;
            float det=u.x*v.y-u.y*v.x;
            if(fabsf(det)<1.e-8f)continue;
            float inv=1.f/det;
            int x0=max(0,int(min({p.x,b.pos.x,c.pos.x}))),x1=min(w-1,int(max({p.x,b.pos.x,c.pos.x})));
            int y0=max(0,int(min({p.y,b.pos.y,c.pos.y}))),y1=min(h-1,int(max({p.y,b.pos.y,c.pos.y})));
            for(int y=y0;y<=y1;y++)for(int x=x0;x<=x1;x++){
                float s=((x-p.x)*v.y-(y-p.y)*v.x)*inv,t=((y-p.y)*u.x-(x-p.x)*u.y)*inv;
                if(s<0||t<0||s+t>1.00001f)continue;
                float z=p.z+s*u.z+t*v.z;
                int k=y*w+x;
                if(z<=layer[k].z||z<=pixels[k].z)continue;
                V n=(a.normal*(1-s-t)+b.normal*s+c.normal*t).unit();
                layer[k]={z,shade(f.color,n)};
            }
        }
        for(int k=0;k<w*h;k++){
            V col=pixels[k].color;
            if(layer[k].z>pixels[k].z)col=col*(1-alpha)+layer[k].color*alpha;
            for(float q:{col.x,col.y,col.z})*output++=uint8_t(clamp(q,0.f,255.f));
        }
        return 1;
    }catch(...){return 0;}
}
