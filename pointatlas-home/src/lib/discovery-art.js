// A 和 B 使用相同的主题色与本地插画。所有 SVG 均由静态图形生成。
const colors = {
  animal: ['#e69431', '#ffebbb', '#964916'],
  plant: ['#54ae89', '#d7f2db', '#20664f'],
  life: ['#598bdc', '#d8eaff', '#265fa9'],
  space: ['#9881d8', '#ebe3ff', '#6442a5'],
  nature: ['#45a6b6', '#d7f0f6', '#116275'],
  build: ['#df8367', '#ffe1d8', '#91442e'],
  unknown: ['#7993b1', '#e8eff9', '#3e5979']
}

export function themeInk(id) {
  const [line, fill, ink] = colors[id] || colors.unknown
  return { line, fill, ink }
}

const dark='#213d52',white='#fffdf6'
const path=(d,stroke=dark,w=3,fill='none',attr='')=>'<path d="'+d+'" fill="'+fill+'" stroke="'+stroke+'" stroke-width="'+w+'" '+attr+'/>'
const g=(x,y,content,s=1,r=0,attr='')=>'<g transform="translate('+x+' '+y+') rotate('+r+') scale('+s+')" '+attr+'>'+content+'</g>'
const oval=(x,y,r,ry,c,stroke='none',w=2.8)=>'<ellipse cx="'+x+'" cy="'+y+'" rx="'+r+'" ry="'+ry+'" fill="'+c+'" stroke="'+stroke+'" stroke-width="'+w+'"/>'
const circle=(x,y,r,c,stroke='none',w)=>oval(x,y,r,r,c,stroke,w)
const box=(x,y,w,h,r,fill,s='none',sw=1.8,attr='')=>'<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="'+r+'" stroke="'+s+'" stroke-width="'+sw+'" fill="'+fill+'" '+attr+'/>'
const bee=oval(-7,-15,10,16,'#d9f3ff',dark)+oval(9,-17,10,15,'#d9f3ff',dark)+oval(0,3,24,17,'#ffd052',dark)+path('M-10 -11Q-16 3 -10 17M1 -13Q-5 3 1 19',dark,6)+circle(15,1,2.6,dark)+path('M20 -7Q24 -19 30 -17M22 6Q17 9 15 6',dark,2.4)+path('M-24 2l-7 2 7 3',dark,2,dark)
const peng=oval(-9,25,10,4,'#ffb738',dark)+oval(9,25,10,4,'#ffb738',dark)+oval(0,-2,21,28,'#284661',dark)+oval(0,4,16,21,white)+circle(-8,-6,6.4,white)+circle(8,-6,6.4,white)+circle(-7,-6,2.5,dark)+circle(7,-6,2.5,dark)+path('M-5 0L0 -3L6 0L0 5Z',dark,1.5,'#ffb738')+path('M-19 4L-25 13M19 4L25 13',dark,5)
const leaf=path('M0 20C-4 9 -25 -1 -30 -8Q-29 -22 -16 -22Q-10 -28 -3 -24L0 -13L4 -23Q13 -29 20 -21Q31 -21 31 -6Q12 1 0 20Z',dark,2.7,'#ffcf49')+path('M0 18L-16 -13M0 18L16 -13M0 18L3 -8M0 18Q3 25 -2 31','#916626',2)
let flower=path('M-9 29Q-1 10 0 -6M-6 20Q-21 25 -23 9Q-11 9 -6 20M-4 13Q1 3 14 6Q10 19 -4 13','#37765a',2.7,'#78c786')
for(let i=0;i<10;i++)flower+=g(0,-9,path('M0 0V-16 M-4 -18Q0 -14 4 -18','#48666f',1.8)+circle(0,-16,3.1,white,'#48666f',1.5),1,i*36)
flower+=circle(0,-9,6,'#fbc854',dark,2)
const compass=circle(0,-26,6,'#ffe07e',dark)+circle(0,2,25,'#ffd46d',dark)+circle(0,2,19,white,dark,2)+path('M-11 16L-3 -2L11 -12L4 6Z',dark,2,'#88ccf3')+path('M-3 -2L11 -12L4 6Z',dark,1.6,'#ff755d')+circle(0,2,2.4,dark)
const clock=path('M-18 -23Q-18 -6 -4 0Q-18 7 -18 22H18Q18 7 4 0Q18 -6 18 -23Z',dark,3,'#e0f4ff')+path('M-12 -14Q-7 -4 0 -3Q8 -5 12 -14Z M-13 18L0 9L13 18Z','#f5ac39',2,'#ffcb54')+path('M0 -1V7','#f5ac39',2)+box(-23,-28,46,7,3,'#d78e54',dark,2.5)+box(-23,21,46,7,3,'#d78e54',dark,2.5)

const motifs = {
  'animal-bee': bee, 'animal-penguin': peng,
  'plant-ginkgo': leaf, 'plant-dandelion': flower,
  'life-compass': compass, 'life-hourglass': clock
}

export function discoveryIcon(id) {
  if (!Object.hasOwn(motifs, id)) return ''
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-36 -36 72 72" stroke-linecap="round" stroke-linejoin="round">' + motifs[id] + '</svg>'
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg)
}
