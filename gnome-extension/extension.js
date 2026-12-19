import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const COLORS = [[0,[.94,.30,.34]],[.2,[.95,.47,.25]],[.45,[.94,.75,.29]],[.7,[.58,.82,.33]],[1,[.20,.80,.52]]];
function color(f) {
    f = Math.max(0, Math.min(1, f));
    for (let i=1;i<COLORS.length;i++) {
        const [v,b]=COLORS[i], [u,a]=COLORS[i-1];
        if (f<=v) return a.map((x,j)=>x+(b[j]-x)*(f-u)/(v-u));
    }
    return COLORS[COLORS.length-1][1];
}
function rect(cr,x,y,w,h,c,a=1) {
    cr.setSourceRGBA(...c,a); cr.rectangle(x,y,w,h); cr.fill();
}
function drawMeter(cr,w,h,cell,stale) {
    const disabled=cell.disabled, f=cell.fraction;
    const neutral=[.62,.66,.72], c=disabled||f===null||stale?neutral:color(f);
    const y=3, bh=h-6, gap=1.4, n=10, sw=(w-(n-1)*gap)/n;
    for(let i=0;i<n;i++) {
        const x=i*(sw+gap);
        rect(cr,x,y,sw,bh,c,.20);
        if (!disabled && f!==null) {
            const fill=Math.max(0,Math.min(1,f*n-i));
            if(fill>0) rect(cr,x,y,sw*fill,bh,c,.98);
        }
    }
    if(disabled||f===null) rect(cr,w*.30,h/2-.65,w*.40,1.3,neutral,.95);
    else if(f===0) { // empty is still unmistakably red
        cr.setSourceRGBA(...c,.9); cr.setLineWidth(1); cr.rectangle(.5,y+.5,w-1,bh-1); cr.stroke();
    }
}
function drawHistory(cr,w,h,cell,stale) {
    const neutral=[.62,.66,.72], points=cell.history??[];
    rect(cr,0,h-2,w,1,neutral,.35);
    if(cell.disabled || cell.fraction===null) {rect(cr,w*.30,h/2-.65,w*.40,1.3,neutral,.8);return;}
    if(!points.some(v=>v!==null)) {rect(cr,w*.3,h/2,w*.4,1,neutral,.7);return;}
    const dx=w/Math.max(1,points.length), y=v=>h-3-v*(h-6);
    let prev=null;
    points.forEach((v,i)=>{
        if(v===null){prev=null;return;}
        const x=(i+.5)*dx, yy=y(v), c=stale?neutral:color(v);
        rect(cr,x-dx*.33,yy,Math.max(.7,dx*.66),Math.max(1,h-2-yy),c,.40);
        cr.setSourceRGBA(...c,1); cr.setLineWidth(1.25);
        if(prev){cr.moveTo(prev[0],prev[1]);cr.lineTo(x,yy);cr.stroke();}
        else {cr.arc(x,yy,.8,0,Math.PI*2);cr.fill();}
        prev=[x,yy];
    });
}
function graphic(cell,mode,stale) {
    const area=new St.DrawingArea({width:mode==='sparklines'?42:36,height:18,y_align:Clutter.ActorAlign.CENTER});
    area.connect('repaint',()=>{
        const cr=area.get_context();
        try {const [w,h]=area.get_surface_size(); if(mode==='sparklines')drawHistory(cr,w,h,cell,stale);else drawMeter(cr,w,h,cell,stale);}
        finally {cr.$dispose();}
    });
    return area;
}
function label(text,style='') {return new St.Label({text,style,y_align:Clutter.ActorAlign.CENTER});}
// Branded SVGs are bundled locally, so the panel needs no network access.
function brandLogo(extension, group) {
    const name=String(group.name ?? '').toLowerCase();
    const brand=name.includes('openai') || name.includes('codex')?'openai':
        name.includes('gemini')?'gemini':name.includes('claude')?'claude':null;
    if (brand) {
        const file=extension.dir.get_child('icons').get_child(brand+'.svg');
        if (file.query_exists(null)) {
            try {
                return new St.Icon({gicon:new Gio.FileIcon({file}),icon_size:18,
                    y_align:Clutter.ActorAlign.CENTER, accessible_name:group.name});
            } catch (e) { console.warn(`GNOME AI Quota logo ${brand}: ${e}`); }
        } else console.warn(`GNOME AI Quota logo missing: ${file.get_path()}`);
    }
    return label(group.short,'font-weight: bold;');
}

function pct(c){return c.disabled||c.fraction===null?'—':`${Math.round(c.fraction*1000)/10}%`;}

export default class QuotaPanel extends Extension {
    enable() {
        this._dir=GLib.build_filenamev([GLib.get_user_data_dir(),'gnome-ai-quota']);
        this._heartbeat=GLib.build_filenamev([this._dir,'panel-heartbeat']);
        this._snapshot=Gio.File.new_for_path(GLib.build_filenamev([this._dir,'panel-state.json']));
        this._button=new PanelMenu.Button(0.0,'GNOME AI Quota',false);
        this._box=new St.BoxLayout({style:'spacing: 5px;'}); this._button.add_child(this._box);
        this._detail=new PopupMenu.PopupMenuSection();this._button.menu.addMenuItem(this._detail);
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const launch=(...args)=>{try{Gio.Subprocess.new([GLib.build_filenamev([GLib.get_home_dir(),'.local','bin','gnome-ai-quota']),...args],Gio.SubprocessFlags.NONE);}catch(e){console.error(e);}};
        this._button.menu.addAction('Open dashboard / change display mode',()=>launch());
        this._button.menu.addAction('Refresh now',()=>launch('--refresh'));
        this._button.menu.addAction('Quit monitor',()=>launch('--quit'));
        Main.panel.addToStatusArea(this.uuid,this._button,0,'right');
        this._button.hide(); this._last='';
        this._timer=GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT,3,()=>{this._update();return GLib.SOURCE_CONTINUE;});
        this._update();
    }
    _update() {
        try {
            GLib.mkdir_with_parents(this._dir,0o700);
            const [ok,contents]=this._snapshot.load_contents(null);
            if(!ok) throw Error('no snapshot');
            const raw=new TextDecoder().decode(contents), data=JSON.parse(raw);
            if(Date.now()/1000-data.published>15 || !data.groups?.length || data.mode==='text') {this._button.hide();this._last='';GLib.unlink(this._heartbeat);return;}
            this._button.show();
            // Exclude heartbeat timestamp so unchanged graphics are not reconstructed every poll.
            delete data.published;const fingerprint=JSON.stringify(data);
            if(fingerprint===this._last){GLib.file_set_contents(this._heartbeat,new TextEncoder().encode('active'));return;}
            this._last='';this._box.destroy_all_children();this._detail.removeAll();
            if(data.stale)this._box.add_child(label('!', 'color: #f2b45f; font-weight: bold;'));
            let lastSource=null;
            for(let i=0;i<data.groups.length;i++) {
                const group=data.groups[i];
                if(i)this._box.add_child(label('│','color: #89919d;'));
                if(group.source!==lastSource) {
                    this._box.add_child(label(group.source_label??group.source,'font-size: 0.85em; font-weight: bold;'));
                    lastSource=group.source;
                }
                this._box.add_child(brandLogo(this,group));
                for(const cell of group.cells) {
                    this._box.add_child(graphic(cell,data.mode==='sparklines'?'sparklines':'meters',data.stale));
                    if(data.mode==='hybrid')this._box.add_child(label(pct(cell),'font-size: 0.9em;'));
                    const window=cell.window==='weekly'?'Weekly':'5-hour';
                    const reset=cell.reset&&!cell.disabled?` · ${new Date(cell.reset).toLocaleString()}`:'';
                    const item=new PopupMenu.PopupMenuItem(`${group.source_label??group.source} · ${group.name} · ${window}: ${cell.disabled?'Disabled':pct(cell)}${reset}`,{reactive:false});this._detail.addMenuItem(item);
                }
            }
            if(data.mode==='sparklines')this._detail.addMenuItem(new PopupMenu.PopupMenuItem(`History: last ${data.hours} hours · gaps = no enabled samples`,{reactive:false}));
            if(data.stale)this._detail.addMenuItem(new PopupMenu.PopupMenuItem('Warning: last known quota, refresh failed or overdue',{reactive:false}));
            this._last=fingerprint;GLib.file_set_contents(this._heartbeat,new TextEncoder().encode('active'));
        } catch(e) {this._button.hide();this._last='';GLib.unlink(this._heartbeat); if(this._error!==String(e)){this._error=String(e);console.debug(`GNOME AI Quota panel: ${e}`);}}
    }
    disable() {
        if(this._timer){GLib.source_remove(this._timer);this._timer=0;}
        if(this._button){this._button.destroy();this._button=null;}
        if(this._heartbeat)GLib.unlink(this._heartbeat);
        this._snapshot=null;
    }
}
