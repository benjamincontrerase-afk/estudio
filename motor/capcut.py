"""Proyecto de CapCut para Mac desde un plan: clips separados, textos, voz y música en sus pistas.

CapCut no publica este formato. Se copia de una muestra hecha por la dueña de la cuenta (cuentas/<cuenta>/capcut/), que nunca sale del PC.
"""
import copy
import json
import re
import shutil
import time
import uuid
import zipfile

from . import acabado, edicion, estilo_capcut, montaje, ritmo, video

nid = lambda: str(uuid.uuid4()).upper()
us = lambda s: round(s * 1e6)
FPS = montaje.FPS


def hay_muestra(cuenta):
    return bool(estilo_capcut.molde(cuenta))


def _texto(base, texto, grande=False):
    m = copy.deepcopy(base)
    m["id"], plano, st = nid(), "", []
    letra = json.loads(base["content"])["styles"][0]["font"]
    for i, x in enumerate(re.split(r"\*", texto)):
        if not x:
            continue
        a, cur = len(plano.encode("utf-16-le")) // 2, bool(i % 2)
        plano += x
        st.append(dict(fill=dict(content=dict(solid=dict(color=[1, .933, .745] if cur else [1, 1, 1]), render_type="solid")), range=[a, len(plano.encode("utf-16-le")) // 2],
                       size=(15 if cur else 13) if grande else (9.5 if cur else 8), bold=not cur, italic=cur, font=letra))
    m["content"] = json.dumps(dict(styles=st, text=plano), ensure_ascii=False, separators=(",", ":"))
    m.update(font_size=float(st[0]["size"]), is_rich_text=len(st) > 1, has_shadow=True, shadow_color="#000000", shadow_alpha=.45)
    return m


def _pinta(q, texto, tam=0, desde=0):
    """Un tramo con la letra, el color y la sombra de su caption."""
    n = len(texto.encode("utf-16-le")) // 2
    return copy.deepcopy(q["st"]) | dict(range=[desde, desde + n], size=tam or q["tam"]), desde + n


def _como_caption(q, texto, a, b, grupo):
    """El mismo material que hace CapCut al generar captions: así se editan todos juntos en su panel de captions."""
    m, ws = copy.deepcopy(q["m"]), texto.split()
    st, _ = _pinta(q, texto)
    c = json.dumps(dict(styles=[st], text=texto), ensure_ascii=False, separators=(",", ":"))
    paso_, t, salen = (b - a) * 1000 / max(1, sum(len(w) + 1 for w in ws)), 0., dict(start_time=[], end_time=[], text=[])
    for i, w in enumerate(ws):
        for y, n in ([(" ", 1)] if i else []) + [(w, len(w))]:
            salen["start_time"].append(round(t))
            t += n * paso_
            salen["end_time"].append(round(t))
            salen["text"].append(y)
    m.update(id=nid(), content=c, base_content=c, recognize_text=texto, words=salen, recognize_task_id="", group_id=grupo)
    return m


def _como_titulo(e, texto):
    """El título, con sus dos letras y más grande. Va como texto normal, aparte de los captions."""
    b, a = e["base"], e["acento"] or e["base"]
    m, plano, st, n = copy.deepcopy(b["m"]), "", [], 0
    for i, x in enumerate(texto.split("*")):
        if x:
            q = a if i % 2 else b
            y, n = _pinta(q, x, round(q["tam"] * 1.3, 1), n)
            st.append(y)
            plano += x
    c = json.dumps(dict(styles=st, text=plano), ensure_ascii=False, separators=(",", ":"))
    m.update(id=nid(), type="text", content=c, base_content="", recognize_text="", recognize_task_id="", group_id="", add_type=0, language="", font_size=st[0]["size"], is_rich_text=len(st) > 1,
             words=dict(start_time=[], end_time=[], text=[]), fonts=[f for q in ((b, a) if len(st) > 1 else (b,)) for f in copy.deepcopy(q["m"]["fonts"])])
    return m


def armar(cuenta, pid, plan, x, nombre, destino, clave=None):
    """x: lo que devolvió montaje.armar. Escribe destino (zip) con la carpeta del proyecto adentro."""
    M, clave = estilo_capcut.molde(cuenta), clave or (cuenta.id, pid)
    d = json.loads((M / "draft_info.json").read_text("utf-8"))
    meta = json.loads((M / "draft_meta_info.json").read_text("utf-8"))
    S, T, N = copy.deepcopy(d["materials"]), copy.deepcopy(d["tracks"]), {k: [] for k in d["materials"]}
    d["materials"] = N
    por = {q["id"]: (k, q) for k, v in S.items() for q in v if isinstance(q, dict)}
    raiz = f"{meta['draft_root_path']}/{nombre}"
    base = destino.parent / f"capcut{pid}"
    shutil.rmtree(base, ignore_errors=True)
    out = base / nombre
    (out / "clips").mkdir(parents=True)
    mapa = []

    def seg(b, mat, ini, dura, fuente, v=1.):
        s = copy.deepcopy(b)
        s.update(id=nid(), material_id=mat, speed=float(v), target_timerange=dict(start=us(ini), duration=us(dura)),
                 source_timerange=fuente and dict(start=us(fuente[0]), duration=us(fuente[1])))
        refs = []
        for r in b["extra_material_refs"]:
            tipo, q = por[r]
            if tipo == "beats":
                continue
            q = copy.deepcopy(q) | dict(id=nid())
            if tipo == "speeds":
                q["speed"] = float(v)
            N[tipo].append(q)
            refs.append(q["id"])
        s["extra_material_refs"] = refs
        mapa.append(s["id"])
        return s
    try:
        pista = {q: next(t for t in T if t["type"] == q) for q in ("video", "text", "audio")}
        molde = {q: t["segments"][0] for q, t in pista.items()}
        nueva = lambda q: copy.deepcopy(pista[q]) | dict(id=nid(), segments=[])
        vt, tt, rt, vz, mu = nueva("video"), nueva("text"), nueva("text"), nueva("audio"), nueva("audio")
        # cada clip va una vez, solo la parte que se usa y con 2 segundos de aire a cada lado para poder alargarla
        usos = {}
        for q in x["cortes"]:
            a, b = usos.get(q["c"]["s"], (1e9, 0))
            usos[q["c"]["s"]] = (min(a, q["ini"]), max(b, q["ini"] + q["n"] / FPS * q["v"]))
        with cuenta.db() as con:
            nombres = {r[0]: r[1] for r in con.execute(f"SELECT sha,nombre FROM medios WHERE sha IN ({','.join('?' * len(usos))})", list(usos))}
        clips, usados = {}, set()
        for i, (s, (a, b)) in enumerate(usos.items()):
            montaje.avanza(clave, f"Proyecto de CapCut: clip {i + 1} de {len(usos)}", i, len(usos))
            a, b = max(0, a - 2), min(x["datos"][s]["segundos"], b + 2)
            f = re.sub(r"[^\w-]+", "_", (nombres.get(s) or "clip").rsplit(".", 1)[0])[:40] or "clip"
            f = f if f not in usados else f"{f}_{i}"
            usados.add(f)
            r = out / "clips" / f"{f}.mov"
            dato = x["datos"][s]
            montaje._corre(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", x["rutas"][s].resolve(), "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                            f"fps={FPS},scale='min(1080,iw)':-2" + video.a_normal(dato) + ",format=yuv420p", *edicion.COLOR, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-maxrate", "16M", "-bufsize", "32M",
                            "-c:a", "aac", "-b:a", "160k", "-map_metadata", "-1", "-movflags", "+faststart", r])
            w, h = montaje.medidas(r)
            largo, li = montaje._segundos(r), str(uuid.uuid4())
            v = copy.deepcopy(S["videos"][0])
            v.update(id=nid(), unique_id="", path=f"{raiz}/clips/{r.name}", material_name=r.name, width=w, height=h, duration=us(largo), local_material_id=li, has_audio=dato["audio"])
            N["videos"].append(v)
            clips[s] = (v["id"], a, largo, li, r.name, w, h)
        for q in x["cortes"]:
            mat, corre, largo = clips[q["c"]["s"]][:3]
            dura = q["n"] / FPS
            ini = max(0, min(q["ini"] - corre, largo - dura * q["v"]))
            s = seg(molde["video"], mat, q["desde"] / FPS, dura, (ini, dura * q["v"]), q["v"])
            vol = 0. if q["c"].get("mudo") or x["voces"] else .3
            s.update(volume=vol, last_nonzero_volume=vol or 1.)
            if q["c"].get("z"):
                z, fx, fy = q["c"]["z"]
                s["clip"]["scale"], s["uniform_scale"] = dict(x=z, y=z), dict(on=True, value=z)
                s["clip"]["transform"] = dict(x=(.5 - fx) * (z - 1) * 2, y=-(.5 - fy) * (z - 1) * 2)
            vt["segments"].append(s)

        def poner(pista_, texto, a, b, y, grande=False):
            m = _texto(S["texts"][0], texto, grande)
            N["texts"].append(m)
            s = seg(molde["text"], m["id"], a, b - a, None)
            s["clip"]["transform"] = dict(x=0., y=round(-(y - 960) / 960, 4))
            s["render_index"] = 14000 + len(N["texts"])
            pista_["segments"].append(s)
        cambios, estilo = plan.get("cambios") or {}, estilo_capcut.leer(cuenta)
        v, at = estilo and estilo_capcut.vista(cuenta), nueva("text")
        cuadro = lambda t: round(t * FPS) / FPS

        def suyo(pista_, m, q, a, b, y, orden):      # con el segmento de su proyecto, no con el de la muestra
            N["texts"].append(m)
            an = (q["anim"] or dict(type="sticker_animation", animations=[], multi_language_current="none")) | dict(id=nid())
            N["material_animations"].append(an)
            s = copy.deepcopy(q["s"])
            s.update(id=nid(), material_id=m["id"], target_timerange=dict(start=us(a), duration=us(b - a)), extra_material_refs=[an["id"]], render_index=14000 + orden)
            s["clip"]["transform"] = dict(x=0., y=y)
            mapa.append(s["id"])
            pista_["segments"].append(s)
        if estilo:
            tt, at = ({**copy.deepcopy(q["pista"]), "id": nid(), "segments": []} for q in (estilo["base"], estilo["acento"] or estilo["base"]))
            grupo = f"es-MX_{int(time.time() * 1000)}"
        for n, q in enumerate(montaje.lineas(plan, x["partes"])):
            if q["g"] or not q["t"].strip():
                continue
            if not estilo:
                poner(tt, q["t"], q["a"], q["b"], 1330)
                continue
            for texto, a, b, fuerte in estilo_capcut.partir(q["t"], q["a"], q["b"], v):
                a, b = cuadro(a), max(cuadro(b), cuadro(a) + 2 / FPS)
                pista_, e = (at, estilo["acento"]) if fuerte else (tt, estilo["base"])
                if pista_["segments"]:      # en una misma pista no puede haber dos a la vez
                    antes = pista_["segments"][-1]["target_timerange"]
                    antes["duration"] = min(antes["duration"], us(a) - antes["start"])
                suyo(pista_, _como_caption(e, texto, a, b, grupo), e, a, b, e["y"], n)
        for p, q in zip(plan["partes"], x["partes"]):
            if any(cambios.get(r, r).strip() for r in p.get("rotulo") or []):
                a, t = q["desde"] / FPS, "\n".join(cambios.get(r, r) for r in p["rotulo"] if cambios.get(r, r).strip())
                b, y = min(a + float(p.get("rotulo_dura", 2.6)), a + q["n"] / FPS), int(p.get("alto", 430)) + 67 * (len(p["rotulo"]) - 1)
                if estilo:
                    suyo(rt, _como_titulo(estilo, t), estilo["base"], a, b, round(-(y - 960) / 960, 4), 900)
                else:
                    poner(rt, t, a, b, y, True)

        def audio(pista_, archivo, nombre_, ini, dura, fuente, vol):
            shutil.copy2(archivo, out / "clips" / nombre_)
            m = copy.deepcopy(S["audios"][0])
            m.update(id=nid(), type="extract_music", name=nombre_.rsplit(".", 1)[0], path=f"{raiz}/clips/{nombre_}", duration=us(montaje._segundos(archivo)), music_id="", category_id="", request_id="", app_id=0, check_flag=1)
            N["audios"].append(m)
            s = seg(molde["audio"], m["id"], ini, dura, (fuente, dura))
            s.update(volume=vol, last_nonzero_volume=vol)
            pista_["segments"].append(s)
        lista = acabado.voz_lista(cuenta, plan, [(montaje.voz_de(cuenta, pid, i, plan["partes"][i]), x["partes"][i]["desde"] / FPS) for i in x["voces"]], x["total"] / FPS, out)
        for i, dura in x["voces"].items():
            if lista:      # con su acabado, parte por parte: se pueden mover igual que siempre
                r = out / f"voz_{i + 1}.m4a"
                montaje._corre(["-ss", f"{x['partes'][i]['desde'] / FPS:.4f}", "-t", f"{x['partes'][i]['n'] / FPS:.4f}", "-i", lista, "-c:a", "aac", "-b:a", "192k", r])
                audio(vz, r, r.name, x["partes"][i]["desde"] / FPS, x["partes"][i]["n"] / FPS, 0, 1.)
                r.unlink(missing_ok=True)
                continue
            audio(vz, montaje.voz_de(cuenta, pid, i, plan["partes"][i]), f"voz_{i + 1}.m4a", x["partes"][i]["desde"] / FPS, min(dura, x["partes"][i]["n"] / FPS), 0, 1.)
        for r in ("voz_base.wav", "voz_lista.wav"):
            (out / r).unlink(missing_ok=True)
        total = x["total"] / FPS
        if x["cancion"] and not (plan["musica"].get("guia") or plan["musica"].get("ig")):
            r = ritmo.archivo(cuenta, x["cancion"]["id"])
            audio(mu, r, "musica.m4a", 0, min(total, montaje._segundos(r) - x["empieza"] - .1), x["empieza"], .25 if x["voces"] else .5)
        d["tracks"] = [t for t in (vt, tt, at, rt, vz, mu) if t["segments"]]
        for i, t in enumerate(d["tracks"]):
            for s in t["segments"]:
                s["track_render_index"] = i
        idt, ahora = nid(), int(time.time())
        d.update(id=idt, duration=us(total))
        J = lambda p, o: (p.parent.mkdir(parents=True, exist_ok=True), p.write_text(json.dumps(o, ensure_ascii=False, separators=(",", ":")), "utf-8"))
        molde_local = meta["draft_materials"][0]["value"][-1]
        meta.update(draft_fold_path=raiz, draft_name=nombre, draft_id=nid(), tm_draft_create=ahora * 10 ** 6, tm_draft_modified=ahora * 10 ** 6, tm_duration=us(total))
        meta["draft_materials"] = [dict(type=k["type"], value=[]) for k in meta["draft_materials"]]
        meta["draft_materials"][0]["value"] = [molde_local | dict(create_time=ahora, import_time=ahora, import_time_ms=ahora * 10 ** 6, duration=us(l), extra_info=f, file_Path=f"{raiz}/clips/{f}", id=li, width=w, height=h,
                                                                  roughcut_time_range=dict(duration=us(l), start=0)) for _, _, l, li, f, w, h in clips.values()]
        tl = out / "Timelines" / idt
        for r in M.rglob("*"):      # los archivos auxiliares de la muestra, sin su contenido
            rel = r.relative_to(M)
            if r.is_dir() or rel.parts[0] in ("Timelines", "estilo") or r.name in ("draft_info.json", "draft_meta_info.json", "draft_settings"):
                continue
            for casa in ((out, tl) if rel.parts[0] == "common_attachment" or r.name.startswith("attachment_") else (out,)):
                (casa / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(r, casa / rel)
        for c in ("Resources", "adjust_mask", "matting", "qr_upload", "smart_crop", "subdraft"):
            (out / c).mkdir(exist_ok=True)
        J(out / "draft_meta_info.json", meta)
        v = json.loads((M / "draft_virtual_store.json").read_text("utf-8"))
        v["draft_virtual_store"][1]["value"] = [dict(child_id=c[3], parent_id="") for c in clips.values()]
        J(out / "draft_virtual_store.json", v)
        J(out / "key_value.json", {})
        p = json.loads((M / "Timelines/project.json").read_text("utf-8"))
        p.update(id=nid(), main_timeline_id=idt, create_time=ahora * 10 ** 6, update_time=ahora * 10 ** 6)
        p["timelines"][0].update(id=idt, create_time=ahora * 10 ** 6, update_time=ahora * 10 ** 6)
        J(out / "Timelines/project.json", p)
        l = json.loads((M / "timeline_layout.json").read_text("utf-8"))
        l["dockItems"][0]["timelineIds"] = [idt]
        J(out / "timeline_layout.json", l)
        (out / "draft_settings").write_text(f"[General]\ncloud_last_modify_platform=mac\ndraft_create_time={ahora}\ndraft_last_edit_time={ahora}\nreal_edit_keys=0\nreal_edit_seconds=0\n", "utf-8")
        ids = dict(id_mapping=dict(mapping=[dict(short_id=str(1000 + i), uuid=u) for i, u in enumerate(mapa)], next_index=1000 + len(mapa), version="1.0.0"))
        for c in (out, tl):
            J(c / "draft_info.json", d)
            J(c / "common_attachment/attachment_id_mapping.json", ids)
            (c / "draft_cover.jpg").write_bytes(video.fotos(destino.parent / str(x["version"]) / "1.mp4", 1, 960)[0])
        tmp = destino.with_suffix(".parte")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:      # los videos ya vienen comprimidos
            for r in sorted(out.rglob("*")):
                z.write(r, r.relative_to(base).as_posix() + ("/" if r.is_dir() else ""))
        tmp.replace(destino)
    finally:
        shutil.rmtree(base, ignore_errors=True)
        montaje.PASO.pop(clave, None)
