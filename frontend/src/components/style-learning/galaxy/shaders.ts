/**
 * The dots of the learning screen. Every dot is placed on the graphics card; `scene.ts` only moves about 20
 * smooth numbers per clip.
 *
 * `kind`: 0 a clip's dots, 1 the paper behind a clip, 2 the mascot, 3 the paper behind the mascot, 4 stars.
 */
export const DOT_VERTEX = `precision highp float;
attribute vec2 uv;attribute vec4 q;
uniform float kind,D,T,F,B,yaw,bend,g,d,cell,cells,cover,pulse,e,A,side,happy,odd,shut,night;
uniform vec2 S,O,Z,ptr,head,edge,G;uniform vec3 P,U,V,N,U0,V0;uniform vec4 X;uniform sampler2D tex;
varying float r,al;varying vec2 loc;
float ss(float a){a=clamp(a,0.,1.);return a*a*(3.-2.*a);}
float ink(float c){return texture2D(tex,vec2((c+uv.x)/cells,uv.y)).r;}
vec3 cloud(){float a=q.z*6.2832+T*.09*(1.6-q.y),R=B*(.45+1.5*q.y);return R*(cos(a)*U0+sin(a)*V0)+vec3(0.,(q.x-.5)*B*.22,0.);}
void main(){
 vec3 p;float R0;al=1.;loc=uv*2.-1.;
 if(kind<1.5){
  // a clip: a bent sheet of dots, half of which turn to dust along its style's ring
  vec2 o=(uv-.5)*Z;p=P+vec3(o.x*cos(yaw),o.y,o.x*sin(yaw)-bend*o.x*o.x);R0=ink(cell)*Z.x/72.*.72;al=A;
  if(q.w>.5){
   float k=ss(d*1.9-q.x*.9),lane=floor(q.y*9.)-4.,spread=ss(d*1.5-.5),a=G.y+(q.z-.5)*6.2832*spread+T*.02*lane,R=G.x*(1.+lane*.021+(q.x-.5)*.009);
   vec3 ring=R*(cos(a)*U+sin(a)*V)+N*(q.x-.5)*4.;float arc=sin(k*3.1416);
   p=mix(p,ring,k)+vec3(sin(q.z*20.+p.y*.012),cos(q.y*20.+p.x*.012),q.x)*arc*B*.09;
   float fog=mix(.3,1.,smoothstep(-.9,.6,p.z/B));
   R0=mix(R0,B/460.*(.62+.75*fract(q.y*31.7))*(1.+pulse*1.5*ss(cos(a-T*5.)*.5+.5)),k);al=mix(A,fog,k);
  }else R0*=mix(1.,1.36,ss(d*1.4));
  if(kind>.5)R0=1.;
 }else if(kind>3.5){p=cloud();R0=.45+.7*fract(q.x*17.);al=.34;}
 else if(kind<2.5){
  // the mascot: a wobbling ball, lit from the top left, with its face left out
  vec3 l=q.xyz;float ph=atan(l.y,l.x),w=1.+(.03*sin(2.*ph+.6+T*.5)+.022*sin(3.*ph-1.-T*.37))*length(l.xy);vec3 b=l*vec3(w,.934*w,1.);
  float cy=cos(head.x),sy=sin(head.x),cx=cos(head.y),sx=sin(head.y);
  vec3 n=vec3(b.x,b.y*cx-b.z*sx,b.y*sx+b.z*cx);n=vec3(n.x*cy+n.z*sy,n.y,-n.x*sy+n.z*cy);
  p=P+n*Z.x*.5;R0=Z.x*.0068*(1.-.8*smoothstep(.3,1.,dot(n,vec3(-.68,-.6,.42)*mix(vec3(1.),vec3(-1.,-1.,.55),night))));
  if(l.z>0.){
   vec2 f=vec2(30.+l.x*38.66,20.+l.y*36.1);float h=9.;
   for(int i=0;i<2;i++){float c=i==0?20.:38.;
    h=min(h,length((f-vec2(c,16.))*vec2(1.,1.+shut*8.))-4.7*(1.-happy)+happy*4.);
    if(abs(f.x-c)<6.)h=min(h,abs(f.y-18.+3.6*(1.-(f.x-c)*(f.x-c)/25.))-1.6*happy+(1.-happy)*3.);}
   float k=4.+happy*1.5+odd,x=f.x-29.,y=mix(28.+2.8*(1.-x*x/k/k),29.+1.3*sin(x*.75),odd);
   if(abs(x)<k+.6)h=min(h,abs(f.y-y)-1.4);R0*=clamp(h*1.5,0.,1.);}
  if(n.z<-.12)R0=0.;
 }else{p=P+vec3((uv-.5)*Z*.95,0.);R0=1.;}
 // everything gathers out of one cloud
 if(kind<.5||(kind>1.5&&kind<2.5)){
  float s=kind<.5?q.x:fract(q.x*91.7+q.y*37.3),k=ss(g*1.7-s*.7);vec3 c=cloud();
  if(kind>1.5){float a=s*6.2832+T*.1;c=B*(.4+1.4*fract(q.x*517.3+q.y*271.9+q.z*833.1))*(cos(a)*U0+sin(a)*V0);}
  p=mix(c,p,k)+vec3(cos(s*40.),sin(s*30.),0.)*sin(k*3.1416)*B*.1;R0=mix(.7,R0,k);}
 if(side*p.z<0.)R0=0.;
 float s=F/(F-p.z);vec2 c=O+p.xy*s;R0*=s;
 // the finale: a clip's dots become the picture of its style
 if(kind<.5&&e>0.){
  float k=ss(e*1.6-q.x*.6);vec2 t=X.xy+(uv-.5)*X.zw;float a=sin(c.y*.008+q.y)*3.;
  c=mix(c,t,k)+vec2(cos(a),sin(a))*sin(k*3.1416)*B*.12;R0=mix(R0,ink(cover)*X.z/72.*.72,k);al=mix(al,A,k);}
 if(kind<.5||kind>1.5){vec2 v=c-ptr;float l=length(v)+.01;c+=v/l*pow(max(0.,1.-l/90.),2.)*26.;}
 // dust thins out towards the words, and under the sidebar
 if(kind<.5||kind>3.5)al*=1.-smoothstep(edge.y-46.,edge.y-4.,c.y);
 if(edge.x>0.)al*=smoothstep(edge.x*.62,edge.x*1.12,c.x);
 r=R0*D;gl_Position=vec4(c.x/S.x*2.-1.,1.-c.y/S.y*2.,0.,1.);if(R0<=0.)gl_Position=vec4(9.);gl_PointSize=r*2.+2.;
}`;

/** The words: each dot knows where it was in the last sentence and where it goes in this one. */
export const WORD_VERTEX = `precision highp float;
attribute vec3 a,b;attribute vec2 k;uniform float D,p,T;uniform vec2 S,ptr;varying float r,al;varying vec2 loc;
void main(){
 loc=vec2(0.);float e=clamp(p*1.75-k.x*.75,0.,1.);e=e*e*(3.-2.*e);float w=sin(e*3.1416),q=a.x*.012+k.y*5.;
 vec2 c=mix(a.xy,b.xy,e)+vec2(cos(q+T),sin(q*1.3))*w*(14.+34.*k.y);
 vec2 v=c-ptr;float l=length(v)+.01;c+=v/l*pow(max(0.,1.-l/70.),2.)*16.;
 r=mix(a.z,b.z,e)*D*(1.-w*.25);al=1.;gl_Position=vec4(c.x/S.x*2.-1.,1.-c.y/S.y*2.,0.,1.);
 if(r<=.01)gl_Position=vec4(9.);gl_PointSize=r*2.+2.;
}`;

export const FRAGMENT = `precision highp float;
uniform float kind,A;uniform vec3 paper,tone;varying float r,al;varying vec2 loc;
void main(){
 if((kind>.5&&kind<1.5)||(kind>2.5&&kind<3.5)){float a=kind>2.?1.-smoothstep(.9,.96,length(loc)):A;gl_FragColor=vec4(paper*a,a);return;}
 float l=length(gl_PointCoord-.5)*(r*2.+2.),o=clamp(r-l+.5,0.,1.)*min(1.,r*2.)*al;gl_FragColor=vec4(tone*o,o);
}`;

/** A frame of a playing clip, drawn into its cell on the graphics card: reading it back would stall every frame. */
export const FILM_VERTEX = `attribute vec2 uv;varying vec2 at;void main(){at=uv;gl_Position=vec4(uv*2.-1.,0.,1.);}`;
export const FILM_FRAGMENT = `precision highp float;
uniform sampler2D frame;uniform vec2 crop,levels;uniform float light;varying vec2 at;
void main(){
 float sum=0.;
 for(int x=0;x<3;x++)for(int y=0;y<3;y++){
  vec2 p=at+(vec2(float(x),float(y))-1.)/3.*vec2(1./72.,1./128.);
  sum+=dot(texture2D(frame,(p-.5)*crop+.5).rgb,vec3(.3,.59,.11));}
 float level=pow(clamp((sum/9.-levels.x)/max(levels.y-levels.x,.004),0.,1.),.68);
 gl_FragColor=vec4(sqrt(light>.5?level:1.-level),0.,0.,1.);
}`;
