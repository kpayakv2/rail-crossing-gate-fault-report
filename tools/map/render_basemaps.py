import shapefile, matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon
from matplotlib.collections import PatchCollection, LineCollection
import sys
def load(name):
    return list(shapefile.Reader(name).iterShapeRecords())
C=load('ne_10m_admin_0_countries'); P=load('ne_10m_admin_1_states_provinces_lines'); R=load('ne_10m_railroads')
def hit(b,box):
    if b is None: return False
    w,e,s,n=box
    return not (b[2]<w or b[0]>e or b[3]<s or b[1]>n)
def parts(shape):
    pts=shape.points; idx=list(shape.parts)+[len(pts)]
    for i in range(len(idx)-1): yield pts[idx[i]:idx[i+1]]
def render(out,box,W,H,rw=1.0,prov=True):
    w,e,s,n=box
    fig=plt.figure(figsize=(W/100,H/100),dpi=100)
    ax=fig.add_axes([0,0,1,1]); ax.set_xlim(w,e); ax.set_ylim(s,n); ax.axis('off'); ax.set_aspect('auto')
    fig.patch.set_facecolor('#CFE3EE')
    th=[];oth=[]
    for sr in C:
        if not hit(getattr(sr.shape,"bbox",None),box): continue
        name=sr.record['ADMIN']
        for p in parts(sr.shape):
            (th if name=='Thailand' else oth).append(Polygon(p,closed=True))
    ax.add_collection(PatchCollection(oth,facecolor='#E6E3DA',edgecolor='#A9A396',linewidth=0.8))
    ax.add_collection(PatchCollection(th,facecolor='#F6F4EE',edgecolor='#8C8577',linewidth=1.2))
    if prov:
        segs=[p for sr in P if hit(getattr(sr.shape,"bbox",None),box) for p in parts(sr.shape)]
        ax.add_collection(LineCollection(segs,colors='#D8D2C4',linewidths=0.6))
    segs=[p for sr in R if hit(getattr(sr.shape,"bbox",None),box) for p in parts(sr.shape)]
    ax.add_collection(LineCollection(segs,colors='#3F4A59',linewidths=3.2*rw,capstyle='round'))
    ax.add_collection(LineCollection(segs,colors='#FFFFFF',linewidths=1.4*rw,linestyles=(0,(3,3))))
    fig.savefig(out,dpi=100,facecolor=fig.get_facecolor()); plt.close(fig)
render('th.png',(89.0,114.0,5.5,20.6),1600,1000,0.9)
render('kk.png',(101.49,104.16,16.35,17.95),1600,1000,1.3)
G=[(16.726017,102.869518),(16.819485,102.871762),(17.800099,102.75987),(17.812736,102.756053),(16.689084,102.851123),(16.88648,102.88349)]
for i,(la,ln) in enumerate(G):
    render(f'g{i}.png',(ln-0.1,ln+0.1,la-0.06,la+0.06),1200,750,1.8,False)
print('done')
