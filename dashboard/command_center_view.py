"""Pure rendering helpers for the schematic road map."""
from html import escape
from math import hypot, cos, sin, pi

POSITIONS = {
    "STATION-AMB-01": (95, 120), "STATION-AMB-02": (95, 390),
    "ZONE-A": (365, 115), "ZONE-B": (300, 300), "ZONE-C": (590, 355),
    "LOCATION-HOSP-01": (825, 335), "LOCATION-HOSP-02": (825, 100),
}


def esc(s):
    return escape(str(s), quote=True)


def map_svg(snapshot, previous=None, animate=True):
    network = snapshot["network"]
    locations = network["locations"]
    pos = {n: POSITIONS[n] for n in locations if n in POSITIONS}
    unknown = [n for n in locations if n not in pos]
    for i, n in enumerate(unknown):
        angle = 2*pi*i/max(1,len(unknown))
        pos[n] = (460+280*cos(angle), 250+180*sin(angle))
    lines = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 920 490" width="100%" role="img" aria-label="Live schematic road network">
<defs><pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse"><path d="M24 0H0V24" fill="none" stroke="#26384d" stroke-width="0.65"/></pattern>
<marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L8 4L0 8Z" fill="#71869f"/></marker>
<marker id="red" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L8 4L0 8Z" fill="#ff657b"/></marker></defs>
<rect width="920" height="490" rx="18" fill="#0b1525"/><rect width="920" height="490" rx="18" fill="url(#grid)"/>
<g fill="#17273b" opacity=".75" stroke="#26384d">''']
    for x,y,w,h in [(148,25,140,55),(480,25,115,49),(150,190,83,55),(470,185,85,55),(670,220,95,50),(160,410,130,35),(365,395,100,55),(650,395,115,45)]:
        lines.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6"/>')
    lines.append('</g>')
    for road in network["roads"]:
        a,b = road["origin"],road["destination"]
        if a not in pos or b not in pos: continue
        x,y=pos[a]; X,Y=pos[b]; d=hypot(X-x,Y-y) or 1
        ux,uy=(X-x)/d,(Y-y)/d
        # Opposite directed segments get distinct offsets.
        sx,sy=-uy*5,ux*5
        x,y,X,Y=x+ux*27+sx,y+uy*27+sy,X-ux*29+sx,Y-uy*29+sy
        blocked=road.get("closed",False) or not road.get("available",True)
        color="#ff657b" if blocked else "#465b74"
        dash=' stroke-dasharray="7 5"' if blocked else ''
        marker="red" if blocked else "arrow"
        lines.append(f'<path d="M{x:.1f} {y:.1f}L{X:.1f} {Y:.1f}" fill="none" stroke="{color}" stroke-width="3"{dash} marker-end="url(#{marker})"><title>{esc(a)} → {esc(b)}: {esc(road.get("travel_time"))} min {"BLOCKED" if blocked else ""}</title></path>')
        if blocked:
            mx,my=(x+X)/2,(y+Y)/2
            lines.append(f'<circle cx="{mx}" cy="{my}" r="9" fill="#b71e3c"/><path d="M{mx-4} {my-4}l8 8m0 -8l-8 8" stroke="white" stroke-width="1.8"/>')
    def path_for(nodes):
        return ' '.join(f'{x},{y}' for x,y in (pos[n] for n in nodes)) if nodes and all(n in pos for n in nodes) else ''
    for a in snapshot["ambulances"]:
        m=a.get("mission") or {}
        if not m: continue
        legs=[]
        if not m.get("pickup_completed"):
            legs.append((m.get("pickup_route",[]),"#41b8ff"))
        tr=m.get("transport_route",[])
        if m.get("pickup_completed") and a["location"] in tr:
            tr=tr[tr.index(a["location"]):]
        legs.append((tr,"#39e6b1"))
        for nodes,color in legs:
            path=path_for(nodes)
            if path:
                blocked=m.get("route_blocked")
                lines.append(f'<polyline points="{path}" fill="none" stroke="{"#ff657b" if blocked else color}" stroke-opacity=".83" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="{"5 7" if blocked else "14 6"}"/>')
    incidents={i["location"]:i for i in snapshot["incidents"]}
    hospitals={h["location"]:h for h in snapshot["hospitals"]}
    for n,(x,y) in pos.items():
        incident=incidents.get(n); hospital=hospitals.get(n)
        if incident:
            safe=incident["hazard_status"]=="safe"; color="#39e6b1" if safe else "#ff657b"
            lines.append(f'<circle cx="{x}" cy="{y}" r="52" fill="{color}" opacity=".08"/><circle cx="{x}" cy="{y}" r="39" fill="none" stroke="{color}" stroke-dasharray="4 5" opacity=".7"/>')
            label="SAFE SCENE" if safe else "UNSAFE SCENE"; icon="!"; name=n
        elif hospital:
            color="#39e6b1" if hospital["available_beds"] else "#ff657b"; label=f'{hospital["available_beds"]}/{hospital["total_beds"]} free'; icon="+"; name=hospital["agent_id"]
        elif n.startswith("STATION"):
            color="#41b8ff";label="STATION";icon="S";name=n.replace("STATION-","")
        else:
            color="#91a4bc";label="ROAD JUNCTION";icon="·";name=n
        lines.append(f'<circle cx="{x}" cy="{y}" r="24" fill="#13233a" stroke="{color}" stroke-width="2"/><text x="{x}" y="{y+7}" text-anchor="middle" font-size="24" fill="{color}" font-weight="700">{icon}</text><text x="{x}" y="{y+44}" fill="#e7f0fc" text-anchor="middle" font-size="13" font-weight="700">{esc(name)}</text><text x="{x}" y="{y+58}" fill="{color}" font-size="10" text-anchor="middle">{esc(label)}</text>')
    old={a["agent_id"]:a for a in (previous or {}).get("ambulances",[])}
    for idx,a in enumerate(snapshot["ambulances"]):
        n=a["location"]
        if n not in pos: continue
        x,y=pos[n]; offset=-26+idx*12
        color="#ff657b" if a["phase"]=="out_of_service" else "#39e6b1" if a["phase"]=="available" else "#41b8ff"
        prior=old.get(a["agent_id"],{}); pm=prior.get("mission") or {}
        nodes=pm.get("pickup_route",[]) if prior.get("phase")=="en_route_to_pickup" else pm.get("transport_route",[]) if prior.get("phase")=="transporting" else []
        moving=animate and prior.get("location")!=n and prior.get("location") in nodes and n in nodes
        motion=''
        if moving:
            start,end=nodes.index(prior["location"]),nodes.index(n)
            points=path_for(nodes[start:end+1]) if end>start else ''
            if points:
                motion=f'<animateMotion path="M{points.replace(" "," L")}" dur="0.8s" fill="freeze"/>'
        transform='' if motion else f' transform="translate({x} {y})"'
        lines.append(f'<g{transform}>{motion}<g transform="translate(0 {offset})"><rect x="-22" y="-13" width="44" height="24" rx="6" fill="{color}" stroke="#071322" stroke-width="2"/><rect x="-16" y="-8" width="21" height="12" rx="2" fill="#eff9ff"/><path d="M-9 -6v8m-4 -4h8" stroke="#e74b65" stroke-width="2.5"/><rect x="9" y="-8" width="8" height="9" rx="2" fill="#0d263c"/><circle cx="-13" cy="12" r="4" fill="#071322"/><circle cx="13" cy="12" r="4" fill="#071322"/><text x="0" y="-19" font-size="11" text-anchor="middle" fill="#f2f8ff" font-weight="700">{esc(a["agent_id"])}</text></g></g>')
    lines.append('</svg>')
    return ''.join(lines)
