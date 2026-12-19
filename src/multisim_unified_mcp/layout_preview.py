"""In-memory diagram of a reviewed projection, without running editor commands."""
from base64 import b64encode
from collections import Counter
from io import BytesIO

from .drawing_review import extents


def projected_image(state, original, response):
    from PIL import Image, ImageDraw, ImageFont
    from mcp.types import CallToolResult, ImageContent

    bounds = extents(state)
    if not bounds:
        return response
    left,top,right,bottom = bounds
    scale = min(2, 1510/max(1,right-left), 900/max(1,bottom-top))
    image = Image.new('RGB',(max(420,round((right-left)*scale)+80),round((bottom-top)*scale)+98),'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=14)
    draw.text((14,8),'PLAN   /   simplified geometry      Red = changed routes',font=font,fill='#203457')

    def xy(x,y):
        return round(40+(x-left)*scale),round(60+(y-top)*scale)

    old = {w['id']:w['points'] for w in original['wires']}
    taps = Counter()
    for wire in state['wires']:
        pts = [xy(p['x'],p['y']) for p in wire['points']]
        if len(pts)<2:
            continue
        color = '#cf3829' if old.get(wire.get('id')) != wire['points'] else '#63768c'
        draw.line(pts,fill=color,width=2)
        taps.update((pts[0],pts[-1]))
    for (x,y),count in taps.items():
        if count>=3:
            draw.ellipse((x-3,y-3,x+3,y+3),fill='#172842')
    for part in state['components']:
        b = part['body_bounds']
        x,y = xy(b['left'],b['top'])
        u,v = xy(b['right'],b['bottom'])
        for pin in part['pins']:
            a,c = xy(pin['x'],pin['y'])
            draw.line([(a,c),(min(u,max(a,x)),min(v,max(c,y)))],fill='#2153a3',width=2)
        draw.rectangle((x,y,u,v),fill='#eef5ff',outline='#2153a3',width=2)
        label = next((entry['text'] for entry in part.get('labels', ())
                      if entry['kind']=='reference' and entry.get('text')),part.get('local_ref') or part['ref'])
        center = (y+v)//2 if v-y>=18 and draw.textlength(label,font=font)+4<u-x else y-11
        draw.text(((x+u)//2,center),label,font=font,anchor='mm',fill='#12346a')
    png = BytesIO()
    image.save(png,format='PNG')
    return CallToolResult(content=[ImageContent(type='image',mime_type='image/png',
                          data=b64encode(png.getvalue()).decode('ascii'))],structured_content=response)
