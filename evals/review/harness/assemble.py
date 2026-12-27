import json,os,random,subprocess,glob,shutil,collections
R='/tmp/rv'; repos={'shelf':R+'/shelf','ogy':R+'/ogy','yosefactory':'/home/claude/yosefactory'}
items=[]
for d in sorted(glob.glob(R+'/build/b*/[0-9]*/')):
    j=json.load(open(d+'item.json')); j['_dir']=d; j['_builder']=d.split('/')[-3]+'/'+d.split('/')[-2]; items.append(j)
rng=random.Random(20261227); rng.shuffle(items)
for i,j in enumerate(items): j['id']='c%02d'%(i+1)
groups=collections.defaultdict(list)
for j in items: groups[j['source_commit'][:8]].append(j)
cats=sorted({j['category'] for j in items})
for seed in range(1000):
    r=random.Random(seed); g=list(groups); r.shuffle(g); dev=[]
    for k in g:
        if len(dev)+len(groups[k])<=15 and r.random()<0.4: dev+=groups[k]
    c=collections.Counter(j['category'] for j in dev); tot=collections.Counter(j['category'] for j in items)
    if len(dev)==15 and all(c[k]>=1 and c[k]<=tot[k]*0.42 for k in cats) and c['clean']>=4 and c['real-bug']>=3: break
print('seed',seed,c)
devids={j['id'] for j in dev}
os.makedirs(R+'/set',exist_ok=True)
for j in items:
    j['split']='dev' if j['id'] in devids else 'holdout'
    t=f"{R}/tree/{j['id']}"
    if not os.path.exists(t):
        os.makedirs(t)
        subprocess.run(f"git -C {repos[j['repo']]} archive {j['base_sha']} | tar -x -C {t}",shell=True,check=True)
        subprocess.run("git init -q && git add -A && git -c user.name=a -c user.email=a@a commit -qm base",shell=True,cwd=t,check=True)
        subprocess.run(["git","apply",j['_dir']+'change.patch'],cwd=t,check=True)
    s=f"{R}/set/{j['id']}"; os.makedirs(s,exist_ok=True)
    shutil.copy(j['_dir']+'change.patch',s+'/change.patch')
    if os.path.isdir(j['_dir']+'witness'): shutil.copytree(j['_dir']+'witness',s+'/witness',dirs_exist_ok=True)
    out={k:v for k,v in j.items() if not k.startswith('_')}; out['builder']=j['_builder']
    json.dump(out,open(s+'/item.json','w'),indent=1)
for sp in('dev','holdout'):
    print(sp,len([j for j in items if j['split']==sp]),collections.Counter(j['category'] for j in items if j['split']==sp))
    print(' ',' '.join(sorted(j['id'] for j in items if j['split']==sp)))
