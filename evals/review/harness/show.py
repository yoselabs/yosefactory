import json,glob,sys
R='/tmp/rv'
for cfg in sys.argv[2:]:
    print('==',cfg)
    for f in sorted(glob.glob(R+'/set/*/item.json')):
        j=json.load(open(f))
        if j['split']!=sys.argv[1]: continue
        try:
            o=json.load(open(f"{R}/out/{cfg}/{j['id']}.json"))
        except Exception as e: print(j['id'],'NO OUTPUT',e); continue
        fs=[x for x in o.get('findings',[]) if x.get('severity') in('blocker','major')]
        print(f"{j['id']} {j['category']:14} {o['verdict']:16} | LABEL: {(j['defect'] or {}).get('summary','-')[:150]}")
        for x in fs: print(f"      [{x['severity']}/{x.get('kind')}] {x.get('file','')}: {x.get('what','')[:230]}")
