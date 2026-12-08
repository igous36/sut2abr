"""Batch-scan .sut files (recursive) and dump features as JSON.
Usage: python tools/scan_sut.py <folder> <out.json>"""
import sys, os, io, json, sqlite3, tarfile, re, traceback, struct
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sut2abr as S
from PIL import Image

root = sys.argv[1]
files = sorted(os.path.join(dp, f) for dp, _, fs in os.walk(root) for f in fs if f.lower().endswith(".sut"))
INTS = ["Opacity", "CompositeMode", "BrushSize", "BrushHardness", "BrushInterval", "BrushAutoIntervalType", "BrushThickness",
        "BrushRotation", "BrushRotationEffector", "BrushRotationRandomScale", "BrushUsePatternImage", "BrushPatternOrderType",
        "BrushPatternOrderType2", "BrushUseSpray", "BrushSpraySize", "BrushSprayDensity", "BrushSprayBias",
        "BrushRotationEffectorInSpray", "BrushRotationRandomInSpray", "BrushUseWaterColor", "BrushUseWaterColor2", "BrushMixColor",
        "BrushChangePatternColor", "BrushHueChange", "BrushSaturationChange", "BrushValueChange", "BrushUseWaterEdge",
        "UseDualBrush", "TextureDensity", "BrushFlow", "BrushBlendPatternByDarken", "BrushRibbon", "BrushSizeUnit", "BrushSpraySizeUnit", "BrushPatternReverseHorizontal", "BrushPatternReverseVertical"]
EFF = ["BrushSizeEffector", "BrushOpacityEffector", "BrushFlowEffector", "BrushIntervalEffector", "BrushThicknessEffector",
       "BrushHueChangeEffector", "BrushSpraySizeEffector", "BrushSprayDensityEffector", "TextureDensityEffector", "BrushMixColorEffector"]
out = []
for f in files:
    r = {"file": os.path.relpath(f, root), "size": os.path.getsize(f)}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % f, uri=True)
        r["tables"] = {t: con.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0]
                       for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        m = con.execute("SELECT ToolType, Version FROM Manager").fetchone(); r["tooltype_version"] = list(m)
        r["node"] = [list(x) for x in con.execute("SELECT NodeName, NodeInputOp, NodeOutputOp, NodeVariantID, NodeInstalledVersion FROM Node")]
        mats = []
        if "MaterialFile" in r["tables"]:
            for op, blob in con.execute("SELECT OriginalPath, FileData FROM MaterialFile"):
                info = {"path": op[-60:], "bytes": len(blob)}
                try:
                    tf = tarfile.open(fileobj=io.BytesIO(blob))
                    names = tf.getnames(); info["members"] = names
                    x = [n for n in names if n.endswith("layerData.xml")]
                    if x:
                        xml = tf.extractfile(x[0]).read().decode("utf-8", "replace")
                        info["systemtag"] = re.findall(r'key="systemtag">(.*?)</datalist>', xml, re.S)[0].replace("<data>", "").replace("</data>", ",").split()
                    t = [n for n in names if n.endswith("thumbnail.png")]
                    if t:
                        im = Image.open(io.BytesIO(tf.extractfile(t[0]).read())); info["thumb"] = "%dx%d %s" % (im.width, im.height, im.mode)
                except Exception as e:
                    info["tar_error"] = repr(e)[:80]
                mats.append(info)
        r["materials"] = mats
        con.close()
        s = S.read_sut(f); v = s["variant"]
        r["tips"] = len(s["tips"]); r["texture"] = bool(s["texture_png"])
        r["pattern_paths"] = len(S.blob_paths(v.get("BrushPatternImageArray")))
        r["v"] = {k: v.get(k) for k in INTS if k in v}
        r["eff"] = {k[5:] if k.startswith("Brush") else k: [S.effector(v[k])["flags"], S.effector(v[k])["min"]] for k in sorted(v) if k.endswith("Effector") and isinstance(v.get(k), bytes)}
        r["mapped"] = S.map_params(v)
        if s["tips"]:
            im = Image.open(io.BytesIO(s["tips"][0])); r["tip0"] = "%dx%d %s" % (im.width, im.height, im.mode)
    except Exception:
        r["ERROR"] = traceback.format_exc()
    out.append(r)
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for r in out:
    print("=" * 70)
    print(json.dumps(r, ensure_ascii=False))
