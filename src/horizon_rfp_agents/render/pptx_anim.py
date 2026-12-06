"""PowerPoint entrance builds written straight into the slide XML (python-pptx has no animation API).

The structure mirrors what PowerPoint 2016+ writes for "On Click -> Fade" (presetID 10) and
"On Click -> Appear" (presetID 1) entrance effects:

  p:timing / p:tnLst / p:par / p:cTn[tmRoot] / p:childTnLst / p:seq[mainSeq]
      p:par (one per click, delay=indefinite)
        p:par (delay=0)
          p:par (p:cTn presetClass=entr nodeType=clickEffect|withEffect)
            p:set style.visibility -> visible   (+ p:animEffect filter=fade for Fade)

Rules kept (each one is a known cause of PowerPoint's "repair" prompt or of silent no-ops):
  * every p:cTn id is unique within the slide, numbered from 1, exactly one tmRoot and one mainSeq;
  * every spTgt/@spid references a shape that exists on the slide;
  * p:timing sits after p:transition / p:clrMapOvr and before p:extLst;
  * the visibility value is "visible" (not "vis");
  * p:bldP is written only for text-bearing p:sp targets (never for groups, pictures or graphic frames),
    with a unique (spid, grpId) pair.
"""

from __future__ import annotations

from lxml import etree

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
NSMAP = {"p": P_NS, "a": A_NS}


def _p(tag: str) -> str:
    return f"{{{P_NS}}}{tag}"


class _Ids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> str:
        self.n += 1
        return str(self.n)


def _sub(parent, tag: str, **attrs) -> etree._Element:
    el = etree.SubElement(parent, _p(tag))
    for k, v in attrs.items():
        el.set(k, str(v))
    return el


def _cond(parent_list, delay: str = "0") -> None:
    _sub(parent_list, "cond", delay=delay)


def _effect(parent_child_lst, ids: _Ids, spid: int, node_type: str, effect: str, dur_ms: int) -> None:
    preset = "10" if effect == "fade" else "1"
    par = _sub(parent_child_lst, "par")
    ctn = _sub(
        par,
        "cTn",
        id=ids(),
        presetID=preset,
        presetClass="entr",
        presetSubtype="0",
        fill="hold",
        grpId="0",
        nodeType=node_type,
    )
    _cond(_sub(ctn, "stCondLst"))
    kids = _sub(ctn, "childTnLst")
    st = _sub(kids, "set")
    bhvr = _sub(st, "cBhvr")
    c = _sub(bhvr, "cTn", id=ids(), dur="1", fill="hold")
    _cond(_sub(c, "stCondLst"))
    _sub(_sub(bhvr, "tgtEl"), "spTgt", spid=spid)
    _sub(_sub(bhvr, "attrNameLst"), "attrName").text = "style.visibility"
    _sub(_sub(st, "to"), "strVal", val="visible")
    if effect == "fade":
        ae = _sub(kids, "animEffect", transition="in", filter="fade")
        b2 = _sub(ae, "cBhvr")
        _sub(b2, "cTn", id=ids(), dur=str(dur_ms))
        _sub(_sub(b2, "tgtEl"), "spTgt", spid=spid)


def build_timing(steps: list[list[int]], text_spids: set[int] | None = None, effect: str = "fade", dur_ms: int = 450):
    """Return a <p:timing> element: one click per step; shapes within a step enter together."""
    steps = [s for s in steps if s]
    ids = _Ids()
    timing = etree.Element(_p("timing"), nsmap=NSMAP)
    root_par = _sub(_sub(timing, "tnLst"), "par")
    root = _sub(root_par, "cTn", id=ids(), dur="indefinite", restart="never", nodeType="tmRoot")
    seq = _sub(_sub(root, "childTnLst"), "seq", concurrent="1", nextAc="seek")
    main = _sub(seq, "cTn", id=ids(), dur="indefinite", nodeType="mainSeq")
    main_kids = _sub(main, "childTnLst")
    for step in steps:
        click = _sub(main_kids, "par")
        cc = _sub(click, "cTn", id=ids(), fill="hold")
        _cond(_sub(cc, "stCondLst"), "indefinite")
        inner = _sub(_sub(cc, "childTnLst"), "par")
        ic = _sub(inner, "cTn", id=ids(), fill="hold")
        _cond(_sub(ic, "stCondLst"), "0")
        ikids = _sub(ic, "childTnLst")
        for i, spid in enumerate(step):
            _effect(ikids, ids, spid, "clickEffect" if i == 0 else "withEffect", effect, dur_ms)
    prev = _sub(_sub(seq, "prevCondLst"), "cond", evt="onPrev", delay="0")
    _sub(_sub(prev, "tgtEl"), "sldTgt")
    nxt = _sub(_sub(seq, "nextCondLst"), "cond", evt="onNext", delay="0")
    _sub(_sub(nxt, "tgtEl"), "sldTgt")
    text_spids = text_spids or set()
    bld = [spid for step in steps for spid in step if spid in text_spids]
    if bld:
        lst = _sub(timing, "bldLst")
        for spid in dict.fromkeys(bld):
            _sub(lst, "bldP", spid=spid, grpId="0", animBg="1")
    return timing


def apply_builds(slide, steps: list[list[int]], effect: str = "fade") -> None:
    """Attach builds to a python-pptx slide. ``steps``: list of clicks, each a list of shape ids."""
    sld = slide._element
    for old in sld.findall(_p("timing")):
        sld.remove(old)
    if not any(steps):
        return
    text_spids = set()
    for sp in slide.shapes._spTree.iter(_p("sp")):
        has_text = sp.find(_p("txBody")) is not None and "".join(sp.itertext()).strip()
        if sp.getparent() is slide.shapes._spTree and has_text:
            text_spids.add(int(sp.find(f"{_p('nvSpPr')}/{_p('cNvPr')}").get("id")))
    timing = build_timing(steps, text_spids, effect)
    ext = sld.find(_p("extLst"))
    if ext is not None:
        ext.addprevious(timing)
    else:
        sld.append(timing)


def validate_timing(slide_xml: etree._Element) -> list[str]:
    """Structural checks for a slide's <p:timing>; returns a list of problems (empty = OK)."""
    problems: list[str] = []
    timing = slide_xml.find(_p("timing"))
    if timing is None:
        return problems
    order = [etree.QName(c).localname for c in slide_xml]
    if "extLst" in order and order.index("timing") > order.index("extLst"):
        problems.append("p:timing after p:extLst")
    for t in ("transition", "clrMapOvr", "cSld"):
        if t in order and order.index(t) > order.index("timing"):
            problems.append(f"p:timing before p:{t}")
    ids = [c.get("id") for c in timing.iter(_p("cTn"))]
    if len(ids) != len(set(ids)):
        problems.append("duplicate cTn ids")
    types = [c.get("nodeType") for c in timing.iter(_p("cTn"))]
    if types.count("tmRoot") != 1 or types.count("mainSeq") != 1:
        problems.append("need exactly one tmRoot and one mainSeq")
    shape_ids = {int(c.get("id")) for c in slide_xml.find(_p("cSld")).iter(_p("cNvPr"))}
    for t in timing.iter(_p("spTgt")):
        if int(t.get("spid")) not in shape_ids:
            problems.append(f"spTgt {t.get('spid')} not on slide")
    for s in timing.iter(_p("strVal")):
        if s.get("val") not in ("visible", "hidden"):
            problems.append(f"visibility value {s.get('val')!r}")
    seen = set()
    for b in timing.iter(_p("bldP")):
        key = (b.get("spid"), b.get("grpId"))
        if key in seen:
            problems.append(f"duplicate bldP {key}")
        seen.add(key)
        sp = [
            c
            for c in slide_xml.find(_p("cSld")).iter(_p("sp"))
            if c.find(f"{_p('nvSpPr')}/{_p('cNvPr')}").get("id") == b.get("spid")
        ]
        if not sp:
            problems.append(f"bldP {b.get('spid')} is not a p:sp")
    tnlst, bldlst = timing.find(_p("tnLst")), timing.find(_p("bldLst"))
    if bldlst is not None and list(timing).index(bldlst) < list(timing).index(tnlst):
        problems.append("bldLst before tnLst")
    return problems
