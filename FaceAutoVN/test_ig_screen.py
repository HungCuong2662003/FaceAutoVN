import uiautomator2 as u2
import sys
import json

sys.stdout.reconfigure(encoding='utf-8')
d = u2.connect("127.0.0.1:5557")
print("App current:", d.app_current())
xml = d.dump_hierarchy()
print("XML length:", len(xml))
nodes = []
for el in d.xpath("//*").all():
    t = el.text
    desc = el.attrib.get('content-desc', '')
    cid = el.attrib.get('resource-id', '')
    cls = el.attrib.get('class', '')
    if t or desc or cid:
        nodes.append({"text": t, "desc": desc, "id": cid, "class": cls})
print("Elements:", json.dumps(nodes, ensure_ascii=False, indent=2))
