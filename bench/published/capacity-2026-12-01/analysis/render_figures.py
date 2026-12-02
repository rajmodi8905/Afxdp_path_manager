import ctypes as C
import ctypes.util
import hashlib
import json
from pathlib import Path

base=Path('/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/analysis')
rsvg=C.CDLL(ctypes.util.find_library('rsvg-2'))
cairo=C.CDLL(ctypes.util.find_library('cairo'))
gobject=C.CDLL(ctypes.util.find_library('gobject-2.0'))
def api(lib,name,args,result):
    f=getattr(lib,name);f.argtypes=args;f.restype=result;return f
handle=api(rsvg,'rsvg_handle_new_from_data',[C.c_char_p,C.c_size_t,C.POINTER(C.c_void_p)],C.c_void_p)
render=api(rsvg,'rsvg_handle_render_cairo',[C.c_void_p,C.c_void_p],C.c_int)
image_surface=api(cairo,'cairo_image_surface_create',[C.c_int,C.c_int,C.c_int],C.c_void_p)
pdf_surface=api(cairo,'cairo_pdf_surface_create',[C.c_char_p,C.c_double,C.c_double],C.c_void_p)
context=api(cairo,'cairo_create',[C.c_void_p],C.c_void_p)
status=api(cairo,'cairo_status',[C.c_void_p],C.c_int)
surface_status=api(cairo,'cairo_surface_status',[C.c_void_p],C.c_int)
png=api(cairo,'cairo_surface_write_to_png',[C.c_void_p,C.c_char_p],C.c_int)
finish=api(cairo,'cairo_surface_finish',[C.c_void_p],None)
destroy=api(cairo,'cairo_destroy',[C.c_void_p],None)
destroy_surface=api(cairo,'cairo_surface_destroy',[C.c_void_p],None)
unref=api(gobject,'g_object_unref',[C.c_void_p],None)
records=[]
import xml.etree.ElementTree as ET
for path in sorted(base.glob('*.svg')):
    blob=path.read_bytes();root=ET.fromstring(blob);w,h=int(root.attrib['width']),int(root.attrib['height'])
    error=C.c_void_p();obj=handle(blob,len(blob),C.byref(error));assert obj and not error.value,path
    outputs=[]
    for ext in ('png','pdf'):
        target=path.with_suffix('.'+ext)
        surface=image_surface(0,w,h) if ext=='png' else pdf_surface(str(target).encode(),w,h)
        assert surface_status(surface)==0
        ctx=context(surface);assert render(obj,ctx)==1 and status(ctx)==0
        if ext=='png':assert png(surface,str(target).encode())==0
        destroy(ctx);finish(surface);assert surface_status(surface)==0;destroy_surface(surface)
        outputs.append(dict(file=target.name,sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
    unref(obj);records.append(dict(source=path.name,source_sha256=hashlib.sha256(blob).hexdigest(),outputs=outputs))
(base/'figure-artifacts.json').write_text(json.dumps(dict(renderer='Existing host librsvg and cairo; no installations',figures=records),indent=2)+'\n')
print(f'Exported {len(records)} figures to PDF and PNG using existing host libraries.')
