import AppKit

// Макеты печатного журнала. Координаты отсчитываются от левого верхнего угла.
typealias N = CGFloat
let black="151414", cream="FBF7E8", red="D33119", orange="FF5434", blue="A6D8FF", lemon="F4EF5A", wine="411326", lilac="D0BEFA"
let heavy="HelveticaNeue-CondensedBlack", bold="HelveticaNeue-Bold", regular="HelveticaNeue", mono="Menlo-Bold", serif="TimesNewRomanPSMT", it="TimesNewRomanPS-ItalicMT", fat="Arial-Black"
let dest="docs/visual-concept/"
func color(_ s:String)->NSColor {
 let num=Int(s,radix:16)!
 return NSColor(srgbRed:N(num>>16)/255,green:N(num>>8&255)/255,blue:N(num&255)/255,alpha:1)
}
func rect(_ x:N,_ y:N,_ w:N,_ h:N,_ c:String) {
 color(c).setFill(); NSBezierPath(rect:NSRect(x:x,y:y,width:w,height:h)).fill()
}
func dot(_ x:N,_ y:N,_ d:N,_ c:String,_ pen:N=0){
 let p=NSBezierPath(ovalIn:NSRect(x:x-d/2,y:y-d/2,width:d,height:d))
 color(c).set()
 if pen>0 {p.lineWidth=pen;p.stroke()}else{p.fill()}
}
func stroke(_ a:[(N,N)],_ c:String,_ pen:N=3) {
 let p=NSBezierPath()
 for (i,t) in a.enumerated(){let v=NSPoint(x:t.0,y:t.1);if i==0{p.move(to:v)}else{p.line(to:v)}}
 color(c).setStroke();p.lineWidth=pen;p.stroke()
}
func local(_ x:N,_ y:N,_ angle:N=0,_ sx:N=1,_ sy:N=1,_ draw:()->Void){
 NSGraphicsContext.saveGraphicsState()
 let t=NSAffineTransform();t.translateX(by:x,yBy:y);t.rotate(byDegrees:angle);t.scaleX(by:sx,yBy:sy);t.concat()
 draw()
 NSGraphicsContext.restoreGraphicsState()
}
func text(_ s:String,_ x:N,_ y:N,_ pts:N,_ face:String,_ c:String,_ track:N=0,_ width:N=0,_ anchor:N=0){
 let font=NSFont(name:face,size:pts)!
 let a=NSAttributedString(string:s,attributes:[.font:font,.foregroundColor:color(c),.kern:track])
 let w=a.size().width-track
 let f=width==0 ? 1:width/w
 let l=x-anchor*w*f
 if (l < -5 && x != 0) || (l+w*f)>1085 {print("Проверить поля",s,l,l+w*f)}
 local(l,y,0,f,1){a.draw(at:NSPoint(x:0,y:-font.ascender+font.capHeight))}
}
func art(_ file:String,_ x:N,_ y:N,_ side:N,_ height:N=0,_ shift:N=0){
 let img=NSImage(contentsOfFile:file)!
 let h=height==0 ? side:height
 let size=img.size
 let scale=max(h/size.height,side/size.width)
 let w0=size.width*scale,h0=size.height*scale
 NSGraphicsContext.saveGraphicsState()
 NSBezierPath(rect:CGRect(x:x,y:y,width:side,height:h)).addClip()
 img.draw(in:CGRect(x:x+(side-w0)/2,y:y+(h-h0)/2+shift,width:w0,height:h0),from:.zero,operation:.sourceOver,fraction:1,respectFlipped:true,hints:[.interpolation:NSImageInterpolation.high])
 NSGraphicsContext.restoreGraphicsState()
}
func album(_ file:String,_ x:N,_ y:N,_ side:N,_ height:N=0,_ shift:N=0){
 art("content/covers/"+file+".jpeg",x,y,side,height,shift)
}
let zep="led-zeppelin-led-zeppelin"
func save(_ name:String,_ bg:String,_ w:Int=1080,_ h:Int=1350,_ draw:()->Void){
 let img=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:w,pixelsHigh:h,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
 let ctx=NSGraphicsContext(bitmapImageRep:img)!
 NSGraphicsContext.saveGraphicsState()
 NSGraphicsContext.current=NSGraphicsContext(cgContext:ctx.cgContext,flipped:true)
 ctx.cgContext.translateBy(x:0,y:N(h));ctx.cgContext.scaleBy(x:1,y:-1)
 rect(0,0,N(w),N(h),bg)
 draw()
 NSGraphicsContext.restoreGraphicsState()
 try! img.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:dest+name+".png"))
}
// Знак журнала — звезда в канавках пластинки.
func star(_ x:N,_ y:N,_ r:N,_ c:String){
 local(x,y){
  let p=NSBezierPath()
  p.move(to:CGPoint(x:0,y:-r))
  for i in 0..<4{
   let t=N(i)*N.pi/2
   p.curve(to:CGPoint(x:r*cos(t),y:r*sin(t)),controlPoint1:CGPoint(x:0,y:0),controlPoint2:CGPoint(x:0,y:0))
  }
  color(c).setFill();p.fill()
 }
}
func brand(_ fg:String,_ accent:String,_ label:String,_ n:String){
 for d:N in [47,58,69]{dot(96,85,d,fg,3)}
 star(96,85,21,accent)
 text("Black Magic Woman",145,67,46,bold,fg,-2.1)
 text(label,1016,55,26,mono,fg,0,0,1)
 text(n,1016,92,25,mono,fg,0,0,1)
 rect(64,142,952,4,fg)
}
func stamp(_ x:N,_ y:N,_ d:N,_ fg:String,_ bg:String,_ value:String) {
 local(x,y,-12){
  let p=NSBezierPath()
  for i in 0..<64{
   let angle=N(i)*N.pi/32, r=d*(i%2==0 ? 0.5:0.459)
   let pt=CGPoint(x:cos(angle)*r,y:sin(angle)*r)
   if i==0{p.move(to:pt)}else{p.line(to:pt)}
  }
  p.close();color(bg).setFill();p.fill()
  dot(0,0,d*0.83,fg,2)
  text(value,0,-0.096*d,0.235*d,fat,fg,-2.5,d*0.59,0.5)
 }
}
func foot(_ label:String,_ p:String,_ fg:String){
 rect(64,1215,952,3,fg)
 text(label,64,1252,29,mono,fg)
 text(p,1016,1252,29,mono,fg,0,0,1)
}
save("01-sleeve",cream){
 brand(black,red,"ПЕРВАЯ СТОРОНА","ВЫПУСК 01")
 text("LED ZEPPELIN",56,180,212,heavy,black,-6,967)
 album(zep,0,365,1080,604,128)
 stamp(874,812,244,cream,red,"1969")
 text("Первый альбом",57,991,112,bold,black,-6)
 text("в трёх песнях",57,1096,112,bold,red,-6)
 foot("ГИД ПО ПЛАСТИНКЕ","01 / 04",black)
}
save("02-poster",black){
 brand(cream,lemon,"ПЕРВАЯ СТОРОНА","ВЫПУСК 01")
 for j in 0..<39 {dot(806,773,1050-N(j)*18,blue,3)}
 dot(806,773,345,lemon);dot(806,773,26,black)
 text("1969",1018,187,78,mono,blue,-3,0,1)
 text("СТОРОНА  А",806,844,23,mono,black,0,0,0.5)
 rect(0,151,1080,281,black)
 text("LED",47,182,302,heavy,cream,-10,472)
 rect(0,425,1080,272,black)
 text("ZEPPELIN",47,442,307,heavy,cream,-10,972)
 rect(0,935,1080,415,black)
 text("Первый альбом",56,973,119,bold,lemon,-5)
 text("в трёх песнях",56,1082,119,bold,lemon,-5)
 foot("ГИД ПО ПЛАСТИНКЕ","01 / 04",cream)
}
save("03-archive",wine){
 brand(cream,cream,"ПЕРВАЯ СТОРОНА","ВЫПУСК 01")
 text("Led Zeppelin",540,196,183,serif,cream,-8,957,0.5)
 text("Первый альбом в трёх песнях",540,374,65,it,cream,-1.7,0,0.5)
 dot(690,827,630,black)
 for j in 0..<26 {dot(690,827,616-N(j)*14,"766470",1.3)}
 dot(690,827,217,red)
 dot(690,827,20,black)
 album(zep,75,483,678)
 text("1969",1002,490,40,it,cream,0,0,1)
 foot("ГИД ПО ПЛАСТИНКЕ","01 / 04",cream)
}
func strip(_ file:String,_ names:[String]){
 save(file,"D9D5CD",1160,490){
  for (i,n) in names.enumerated(){art(dest+n+".png",20+380*N(i),20,360,450)}
 }
}
strip("compare",["01-sleeve","02-poster","03-archive"])
let tracks = [
 ("A1","Good Times","Bad Times","Ударные",["Прислушайся к бас-барабану. Слышишь,","как Бонэм в паузах между риффами","выдаёт короткие очереди ударов?"]),
 ("A2","Babe I’m","Gonna Leave You","Динамика",["Сначала слышно, как пальцы касаются","струн. Когда вступает вся группа, гитара","по-прежнему ведёт тот же рисунок."]),
 ("A4","Dazed and","Confused","Бас",["Проследи за басом в начале песни.","Он спускается по ступенькам, а голос","Роберта Планта тянется вверх."])
]
for (i,t) in tracks.enumerated(){
 let bg=[cream,black,cream][i], fg=i==1 ? cream:black
 let ink=[red,lemon,blue][i]
 let tone=i==1 ? black:cream
 save("track-0"+String(i+1),bg){
  brand(fg,i==1 ? lemon:red,"LED ZEPPELIN","1969")
  rect(64,192,952,452,ink)
  NSGraphicsContext.saveGraphicsState()
  NSBezierPath(rect:NSRect(x:64,y:192,width:952,height:452)).addClip()
  if i==0 {
   for k in 0..<24{
    let off=N(k)*12
    dot(812,410,84+off*2,cream,6)
    if k<13 { dot(405,540,20+off*2,black,6) }
   }
   dot(810,411,42,black)
  }else if i==1{
   for k in 0..<44{
    let p=NSBezierPath()
    p.move(to:CGPoint(x:18,y:575+N(k)*4))
    p.curve(to:CGPoint(x:1066,y:115+N(k)*14),controlPoint1:CGPoint(x:712,y:520-N(k)*16),controlPoint2:CGPoint(x:597,y:740-N(k)*4))
    color(black).setStroke();p.lineWidth=5;p.stroke()
   }
  }else{
   for k in 0..<15{
    let p=N(k)
    stroke([(301+p*24,170),(301+p*24,288),(448+p*24,288),(448+p*24,423),(595+p*24,423),(595+p*24,558),(742+p*24,558),(742+p*24,680)],black,11)
   }
  }
  NSGraphicsContext.restoreGraphicsState()
  dot(188,310,172,tone)
  text(t.0,188,281,78,fat,fg,-3,0,0.5)
  text(t.1,59,700,146,heavy,fg,-3)
  text(t.2,59,829,146,heavy,fg,-3)
  for (j,l) in t.4.enumerated(){text(l,64,1000+N(j)*61,51,regular,fg,-1.2)}
  foot("СЛУШАЕМ  /  "+t.3.uppercased(),"0"+String(i+2)+" / 04",fg)
 }
}
strip("inside",["track-01","track-02","track-03"])
save("sabbath",black){
 brand(cream,lilac,"ДВА ГОЛОСА","ВЫПУСК 02")
 text("BLACK SABBATH",56,193,194,heavy,lilac,-6,967)
 NSGraphicsContext.saveGraphicsState();NSBezierPath(rect:NSRect(x:0,y:365,width:1080,height:580)).addClip()
 for j in 0..<18 {dot(540,651,230+N(j)*40,lilac,2)}
 NSGraphicsContext.restoreGraphicsState()
 local(302,659,-7){album("black-sabbath-paranoid",-239,-239,478)}
 local(778,659,7){album("black-sabbath-heaven-and-hell",-239,-239,478)}
 dot(540,659,100,lilac);star(540,659,45,black)
 rect(0,945,1080,405,black)
 text("Оззи или Дио?",56,969,126,bold,cream,-6,897)
 text("Paranoid",64,1110,49,it,lilac,-0.5)
 text("Heaven and Hell",1016,1110,49,it,lilac,-0.5,0,1)
 stroke([(279,1130),(671,1130)],lilac,2)
 foot("1970  /  1980","ВЫБОР СЛУШАТЕЛЯ",cream)
}
save("dio",blue){
 brand(black,black,"СВЯЗИ","ВЫПУСК 03")
 text("ПУТЬ ДИО",55,185,225,heavy,black,-6,968)
 text("Три группы за семь лет",62,406,69,bold,black,-2.8)
 stroke([(124,583),(124,1035)],black,10)
 for (i,p) in [("1975","Rainbow","Ричи Блэкмор зовёт Дио в группу."),("1979","Black Sabbath","Дио сменяет Оззи у микрофона."),("1982","Dio","Ронни собирает свою группу.")].enumerated(){
  let y=553+N(i)*226
  dot(124,y+30,86,black);dot(124,y+30,58,blue);star(124,y+30,30,black)
  text(p.0,198,y+6,52,mono,black,-3)
  text(p.1,364,y-4,85,bold,black,-4)
  text(p.2,198,y+107,49,regular,black,-1.2)
 }
 foot("РОННИ ДЖЕЙМС ДИО","1975 — 1982",black)
}
strip("series",["01-sleeve","sabbath","dio"])
