"""Small, DPI-aware Tk controls shared by the Skydive launcher views."""
import tkinter as tk
from tkinter import font
from pathlib import Path
from functools import lru_cache

from PIL import Image, ImageDraw, ImageTk, ImageOps
from theme import (BG, SURFACE, BORDER, RAIL, ACCENT, BLUE, BLUE_HI, SELECTED,
                   FG, MUTED, DIM, HOVER, UI_FONT, ON_COLOR, SKY, GLOW, mix)


def scale(widget):
    return widget.winfo_fpixels("1i") / 96


def face(widget, size, bold=False):
    return (UI_FONT, -round(scale(widget) * size), "bold" if bold else "normal")


def icon(widget, name, size=20, color=FG):
    """Draw at four times display resolution, then antialias the strokes."""
    return ImageTk.PhotoImage(_glyph(name, round(size*scale(widget)), color), master=widget)


@lru_cache(maxsize=100)
def _glyph(name, size, color):
    canvas = Image.new("RGBA", (size*4, size*4))
    pen = ImageDraw.Draw(canvas)
    k = size/6
    stroke = round(1.8*k)
    def pts(*coords):
        return tuple(round(v*k) for v in coords)
    def line(*coords):
        pen.line(pts(*coords), color, stroke, joint="curve")
        for x,y in ((coords[0],coords[1]),(coords[-2],coords[-1])):
            pen.ellipse(pts(x-.8,y-.8,x+.8,y+.8),fill=color)
    def ring(x,y,r):
        pen.ellipse(pts(x-r,y-r,x+r,y+r),outline=color,width=stroke)
    if name == "Agent":
        for i,h in enumerate([3,7,10,5,2]):
            line(4+i*4,12-h,4+i*4,12+h)
    elif name == "Activity":
        pen.arc(pts(2,2,22,22), -140,165, color,stroke)
        line(2,4,2,9,7,9)
        line(12,7,12,12,16,14)
    elif name == "Models":
        line(12,2,21,7,21,17,12,22,3,17,3,7,12,2)
        line(3,7,12,12,21,7)
        line(12,12,12,22)
    elif name == "Voice":
        pen.rounded_rectangle(pts(8,2,16,15),round(4*k),outline=color,width=stroke)
        pen.arc(pts(4,4,20,19),0,180,color,stroke)
        line(12,18,12,22)
        line(9,22,15,22)
    elif name == "Memory":
        pen.rounded_rectangle(pts(4,3,20,21),round(2*k),outline=color,width=stroke)
        line(9,4,9,20)
        line(12,8,17,8)
        line(12,12,15,12)
    elif name == "Diagnostics":
        line(2,13,6,13,10,4,14,20,18,11,22,11)
    elif name == "Settings":
        for y,x in [(6,8),(12,16),(18,10)]:
            line(3,y,x-2,y)
            line(x+2,y,21,y)
            ring(x,y,2.45)
    elif name == "About":
        ring(12,12,10)
        line(12,11,12,17)
        line(12,7,12,7.4)
    elif name == "background":
        pen.rounded_rectangle(pts(2,3,18,16),round(2*k),outline=color,width=stroke)
        line(7,20,20,20,22,18,22,8)
    elif name == "drive":
        line(4,3,21,10,14,12,20,19,17,22,10,15,8,21,4,3)
    elif name == "guide":
        line(2,12,6,7,12,5,18,7,22,12,18,17,12,19,6,17,2,12)
        ring(12,12,3.5)
    elif name == "arrow":
        line(5,12,19,12)
        line(13,6,19,12,13,18)
    elif name == "stop":
        pen.rounded_rectangle(pts(5,5,19,19),round(3*k),fill=color)
    elif name == "brand":
        pen.arc(pts(1,1,23,24),180,360,SKY,stroke)
        pen.polygon(pts(1,12,6,4,12,1,18,4,23,12),BLUE)
        pen.polygon(pts(1,12,6,4,12,1,8,10),ACCENT)
        pen.polygon(pts(12,1,8,10,16,10),SKY)
        pen.polygon(pts(12,1,16,10,23,12),GLOW)
        for x in (2,8,16,22):
            pen.line(pts(x,11,12,21),color,round(k))
        pen.rounded_rectangle(pts(10,19,14,23),round(k),fill=SKY)
    else:
        raise ValueError(name)
    return canvas.resize((size,size),Image.Resampling.LANCZOS)


def rounded(canvas, width, height, radius, fill, outline=None, bg=None):
    """Retain one antialiased surface image per widget."""
    tag = "surface"
    bg = bg or canvas["bg"]
    key = (width, height, radius, fill, outline, bg)
    if getattr(canvas, "_key", None) == key:
        return
    canvas._key = key
    w,h = max(width,2), max(height,2)
    # Only supersample the corners, even for a maximized window.
    r = min(radius, w//2, h//2)
    image = Image.new("RGB", (w,h), bg)
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((0,0,w-1,h-1),r,fill=fill,outline=outline)
    if r:
        corner = Image.new("RGB", (r*4,r*4), bg)
        ImageDraw.Draw(corner).rounded_rectangle((0,0,r*8-1,r*8-1),r*4,
                                                  fill=fill,outline=outline,width=4)
        corner = corner.resize((r,r), Image.Resampling.LANCZOS)
        image.paste(corner,(0,0))
        image.paste(ImageOps.mirror(corner),(w-r,0))
        image.paste(ImageOps.flip(corner),(0,h-r))
        image.paste(corner.rotate(180),(w-r,h-r))
    canvas._surface = ImageTk.PhotoImage(image,master=canvas)
    canvas.delete(tag)
    canvas.create_image(0,0,anchor="nw",image=canvas._surface,tags=tag)
    canvas.tag_lower(tag)


class Panel(tk.Canvas):
    def __init__(self, parent, padding=17, fill=SURFACE):
        super().__init__(parent, bg=parent["bg"], width=1, height=1, highlightthickness=0)
        self.border = BORDER
        self.inside = tk.Frame(self,bg=fill)
        self.pad = round(scale(self)*padding)
        self.inside.pack(fill="both", expand=True, padx=self.pad,pady=self.pad)
        self.bind("<Configure>", self.paint)

    def paint(self, event=None):
        rounded(self,self.winfo_width(),self.winfo_height(),round(scale(self)*15),
                self.inside["bg"],self.border)


def activate(widget, command):
    """Keyboard activation and cancellable mouse presses for custom controls."""
    widget.configure(takefocus=True, cursor="hand2")
    def release(event):
        if 0 <= event.x < widget.winfo_width() and 0 <= event.y < widget.winfo_height():
            command()
    def key(_):
        command()
        return "break"
    widget.bind("<ButtonRelease-1>",release)
    widget.bind("<Return>",key)
    widget.bind("<space>",key)


class Action(tk.Canvas):
    def __init__(self,parent,text,command,symbol=None,primary=True,width=None,height=40):
        self.k = scale(parent)
        self.face = face(parent,15,True)
        self.title = text
        self.primary = primary
        width = round(width*self.k) if width else (
            font.Font(parent,font=self.face).measure(text)+round((56 if symbol else 32)*self.k))
        super().__init__(parent,width=width,height=round(height*self.k),bg=parent["bg"],
                         bd=0,highlightthickness=0)
        self.symbol = icon(self,symbol,19) if symbol else None
        self.hover = self.down = False
        self.color = BLUE if primary else HOVER
        activate(self,command)
        self.bind("<Configure>",self.paint)
        for event in ("<FocusIn>","<FocusOut>"):
            self.bind(event,self.paint)
        self.bind("<Enter>",lambda e:self.touch(True))
        self.bind("<Leave>",lambda e:self.touch(False))
        self.bind("<ButtonPress-1>",lambda e:self.touch(True, True))
        self.bind("<ButtonRelease-1>",lambda e:self.touch(self.hover),add="+")

    def touch(self,hover,down=False):
        if not self.winfo_exists():
            return
        self.hover,self.down=hover,down
        self.paint()

    def paint(self,event=None):
        w,h=self.winfo_width(),self.winfo_height()
        if w<3:
            return
        color=mix(self.color,BG,.25) if self.down else mix(self.color,ON_COLOR,.1 if self.hover else 0)
        rounded(self,w,h,round(10*self.k),color,ACCENT if self.tk.call("focus")==str(self) else None)
        self.delete("label")
        y=h//2+int(self.down)
        center=w//2
        if self.symbol:
            half=font.Font(self,font=self.face).measure(self.title)//2
            self.create_image(center-half-round(6*self.k),y,image=self.symbol,tags="label")
            center+=round(14*self.k)
        self.create_text(center,y,text=self.title,font=self.face,fill=FG,tags="label")


class Switch(tk.Canvas):
    def __init__(self,parent,text,var,callback=None):
        self.k=scale(parent)
        self.var=var
        self.caption=text
        self.face=face(parent,14)
        w=round(50*self.k)+font.Font(parent,font=self.face).measure(text)
        super().__init__(parent,bg=parent["bg"],width=w,height=round(30*self.k),highlightthickness=0)
        def flip():
            var.set(not var.get())
            if callback:
                callback()
        activate(self,flip)
        var.trace_add("write",self.paint)
        for seq in ("<Configure>","<FocusIn>","<FocusOut>","<Enter>","<Leave>"):
            self.bind(seq,self.paint)

    def paint(self,*args):
        self.delete("all")
        k=self.k
        selected=self.var.get()
        self.create_line(11*k,15*k,27*k,15*k,width=19*k,capstyle="round",
                         fill=BLUE if selected else BORDER)
        x=27 if selected else 11
        self.create_oval((x-6.5)*k,8.5*k,(x+6.5)*k,21.5*k,fill=FG,outline="")
        self.create_text(46*k,15*k,anchor="w",font=self.face,text=self.caption,
                         fill=ACCENT if self.tk.call("focus")==str(self) else FG)


class Rail(tk.Frame):
    def __init__(self,root,names,select):
        self.k=scale(root)
        super().__init__(root,bg=RAIL,width=round(196*self.k))
        self.pack_propagate(False)
        self.compact=None
        self.select=select
        self.active=names[0]
        self.brand=tk.Canvas(self,bg=RAIL,height=round(81*self.k),highlightthickness=0)
        self.brand.pack(fill="x")
        self.logo=icon(self,"brand",35)
        self.rows={}
        self.icons={}
        self.hover=""
        for i,name in enumerate(names):
            if i in (2,5):
                tk.Frame(self,bg=BORDER,height=1).pack(fill="x",padx=round(17*self.k),pady=round(10*self.k))
            row=tk.Canvas(self,bg=RAIL,highlightthickness=0,height=round(44*self.k))
            row.pack(fill="x",padx=round(9*self.k),pady=round(2*self.k))
            self.rows[name]=row
            self.icons[name]=[icon(self,name,21,c) for c in (MUTED,ACCENT)]
            activate(row,lambda n=name:self.select(n))
            row.bind("<Enter>",lambda e,n=name:self.highlight(n))
            row.bind("<Leave>",lambda e:self.highlight(""))
            for seq in ("<Configure>","<FocusIn>","<FocusOut>"):
                row.bind(seq,lambda e,n=name:self.draw(n))
        self.fit(False)

    def fit(self,compact):
        if self.compact == compact:
            return
        self.compact=compact
        k=self.k
        self.config(width=round((80 if compact else 193)*k))
        self.brand.delete("all")
        self.brand.config(height=round((60 if compact else 85)*k))
        self.brand.create_image((40 if compact else 36)*k,(29 if compact else 42)*k,image=self.logo)
        if not compact:
            self.brand.create_text(62*k,41*k,anchor="w",text="Skydive",font=face(self,21,True),fill=FG)
            self.brand.create_text(147*k,44*k,anchor="w",text="Mini",font=face(self,14,True),fill=SKY)
        self.redraw()

    def highlight(self,name):
        old=self.hover
        self.hover=name
        for key in (old,name):
            if key:
                self.draw(key)

    def redraw(self):
        for name in self.rows:
            self.draw(name)

    def draw(self,name):
        c=self.rows[name]
        w,h=c.winfo_width(),c.winfo_height()
        if w<5:
            return
        k=self.k
        active=name==self.active
        fill=SELECTED if active else HOVER if self.hover==name else RAIL
        rounded(c,w,h,round(10*k),fill,SKY if c.tk.call("focus")==str(c) else None)
        c.delete("label")
        c.create_image(w/2 if self.compact else 24*k,h/2-7*k if self.compact else h/2,
                       image=self.icons[name][active],tags="label")
        c.create_text(w/2 if self.compact else 46*k,h/2+11*k if self.compact else h/2,
                      text=name,font=face(self,10 if self.compact else 15,active),
                      anchor="center" if self.compact else "w",fill=ACCENT if active else
                      FG if name==self.hover else MUTED,tags="label")


class Banner(tk.Canvas):
    def __init__(self,parent):
        super().__init__(parent,width=1,height=1,bg=BG,highlightthickness=0)
        self.art=Image.open(Path(__file__).parent/"assets"/"alpine.png").convert("RGB")
        self.job=None
        self.bind("<Configure>",self.schedule)

    def schedule(self,event):
        if self.job:
            self.after_cancel(self.job)
        self.job=self.after(42,self.paint)

    def paint(self):
        self.job=None
        w,h=self.winfo_width(),self.winfo_height()
        if min(w,h)<2:
            return
        width=min(w,int(h*2.85))
        image=self.art.resize((width,h),Image.Resampling.LANCZOS)
        fade=Image.new("L",(width,1))
        fade.putdata([round(255*min(1,x/(width*.58))**1.7) for x in range(width)])
        image=Image.composite(image,Image.new("RGB",image.size,BG),fade.resize(image.size))
        base=Image.new("RGB",(w,h),BG)
        base.paste(image,(w-width,0))
        foot=Image.new("L",(1,h))
        foot.putdata([round(255*min(1,(h-y-1)/(h*.22))) for y in range(h)])
        self.picture=ImageTk.PhotoImage(Image.composite(base,Image.new("RGB",base.size,BG),
                                                        foot.resize(base.size)),master=self)
        self.delete("art")
        self.create_image(0,0,image=self.picture,anchor="nw",tags="art")
        self.tag_lower("art")
