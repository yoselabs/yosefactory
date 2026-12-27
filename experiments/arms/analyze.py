import json,glob,math,collections,re,sys
BUG={"seven-runtime-defects","trace-paths-explicit-workspace-root","any-markdown-unclosed-wikilink","git-porcelain-commit-paths-moved-ignored","http-fetch-breaker-never-opens","page-tsv-encoder-guards","any-clock-infinite-elapsed","sqlite-store-readonly-uninitialised"}
rows={}
for p in glob.glob('runs/*/run.json'):
    r=json.load(open(p)); t=r['trial']
    try: s=json.load(open(p.replace('run.json','score.json')))
    except Exception: s={}
    h=s.get('hidden'); hp=bool(h.get('pass')) if isinstance(h,dict) else False
    rows[(r['arm'],r['slug'])]=dict(state=r['state'],hidden=hp,gate=(s.get('gate') or {}).get('ok') if isinstance(s.get('gate'),dict) else None,notes=str(r.get('notes','')),cause=r.get('failure_cause',''),iso=r.get('stage_isolation'),lines=r.get('changed_lines'),secs=r.get('total_seconds'),repo=r['repo'])
slugs=sorted({k[1] for k in rows})
def sign_p(b,d):
    n=b+d
    if n==0: return 1.0
    k=min(b,d); return min(1.0,2*sum(math.comb(n,i) for i in range(k+1))/2**n)
def table(sub,name):
    both=bo=do=nei=0; inv=[]
    for s in sub:
        d=rows.get(('direct',s)); b=rows.get(('bugfix',s))
        if not d or not b: inv.append(s); continue
        if d['hidden'] and b['hidden']: both+=1
        elif b['hidden']: bo+=1
        elif d['hidden']: do+=1
        else: nei+=1
    n=both+bo+do+nei
    print(f"{name}: cases={len(sub)} scored={n} both={both} bugfix-only={bo} direct-only={do} neither={nei} p(two-sided exact)={sign_p(bo,do):.3f} direct_pass={both+do}/{n} bugfix_pass={both+bo}/{n}")
    return dict(both=both,bugfix_only=bo,direct_only=do,neither=nei,n=n,p=sign_p(bo,do))
res={}
res['primary_bugfix_cases']=table([s for s in slugs if s in BUG],'PRIMARY (8 bug-fix cases)')
res['other_cases']=table([s for s in slugs if s not in BUG],'OTHER (feature/new-module cases)')
res['all']=table(slugs,'ALL (descriptive)')
nb=[s for s in slugs if s not in BUG and rows.get(('bugfix',s),{}).get('state')=='blocked']
print("bugfix blocked (reproduce impossible):",nb)
# sensitivity: drop cases where either arm's score is environment-broken or transcripts flagged
print("\nper-case:")
for s in slugs:
    d=rows.get(('direct',s)); b=rows.get(('bugfix',s))
    f=lambda x: f"{x['state']}/{'PASS' if x['hidden'] else 'fail'}/gate={x['gate']}/lines={x['lines']}" if x else '-'
    print(f"{s:46s} D:{f(d)}  B:{f(b)}")
# leak markers
pat=re.compile(r'(/tmp/w/|corpus/|score\.sh|proof\.txt|prep\.sh|solution|github\.com)',re.I)
print("\nleak-marker mentions in notes/stage files:")
flag=collections.defaultdict(list)
for p in glob.glob('runs/*/run.json'):
    r=json.load(open(p)); t=r['trial']
    txt=str(r.get('notes',''))
    for sf in glob.glob(p.replace('run.json','stages/*.md')): txt+=open(sf,errors='ignore').read()
    m=set(x.lower() for x in pat.findall(txt))
    if m-{'solution'}: flag[t]=sorted(m)
for t,m in sorted(flag.items()): print(t,m)
json.dump(dict(summary=res,rows={f"{a}|{s}":v for (a,s),v in rows.items()},leak_flags=flag),open('runs/RESULTS.json','w'),indent=1,default=str)
