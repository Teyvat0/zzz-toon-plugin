import re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
targets = {
  ROOT/'zzz_mmd_toon/shader/toon_lib.py': ['hide_unused_inputs', 'reroute'],
  ROOT/'zzz_mmd_toon/core/validation.py': ['link_key'],
}
def remove_block(text, name):
    pat = re.compile(r'^def %s\(.*?(?=^def |^class |^@|\Z)' % re.escape(name), re.S | re.M)
    new, n = pat.subn('', text)
    return new, n
for path, names in targets.items():
    text = path.read_text(encoding='utf-8')
    for name in names:
        text, n = remove_block(text, name)
        if n != 1:
            print('FAILED', path.name, name, n); sys.exit(1)
        print('removed', path.name, name)
    path.write_text(text, encoding='utf-8')
print('done')
