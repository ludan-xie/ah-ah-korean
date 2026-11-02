import sqlite3, json, io, os
p = r'D:\大创\instance\data.db'
out = {}
out['exists'] = os.path.exists(p)
c = sqlite3.connect(p)
tables = {}
for n, s in c.execute("select name, sql from sqlite_master where type='table'"):
    try:
        cnt = c.execute(f'select count(*) from "{n}"').fetchone()[0]
    except Exception as e:
        cnt = str(e)
    tables[n] = {'sql': s, 'rows': cnt}
out['tables'] = tables
with io.open(r'D:\大创\.tmp_probe.json', 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print('done')
