import uiautomator2 as u2
import re

d = u2.connect('127.0.0.1:5555')
xml = d.dump_hierarchy()

nodes = re.findall(r'<node[^>]+>', xml)
res = []
for n in nodes:
    n_lower = n.lower()
    if any(k in n_lower for k in ['email', 'mật khẩu', 'số di động', 'đăng nhập', 'quên mật khẩu']):
        res.append(n)

from pathlib import Path
out_path = Path(__file__).resolve().parent / 'outputs' / 'login_nodes.txt'
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text('\n'.join(res), encoding='utf-8')
print('Saved', len(res), 'nodes to', out_path)
