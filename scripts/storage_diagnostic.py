import json, pathlib, subprocess
home = pathlib.Path.home()
app = home / 'synapse'
def du(p):
    x = subprocess.run(['du','-skx','--',str(p)], capture_output=True, check=True, timeout=90)
    return int(x.stdout.split()[0])
out=subprocess.check_output(['git','count-objects','-v'],cwd=app).decode()
counts=dict(line.split(': ',1) for line in out.splitlines())
print(json.dumps({'home':du(home),'git':du(app/'.git'),'objects':du(app/'.git/objects'),'packs':du(app/'.git/objects/pack'),'loose_size':counts['size'],'loose_count':counts['count'],'packed_size':counts['size-pack'],'packed_count':counts['packs']},separators=(',',':')))
