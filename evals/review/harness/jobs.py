import json,os,sys,glob,subprocess
R='/tmp/rv'
# cfg -> (ticket?, mode)
CFG={'H':(1,'read'),'S1':(1,'read'),'S2':(1,'read'),'S3':(1,'read'),'O':(1,'read'),'F':(1,'read'),'SN':(0,'read'),'SR':(1,'run'),'SD':(1,'diff'),'FR':(1,'run'),'FD':(1,'diff'),'HD':(1,'diff')}
cfg,split=sys.argv[1],sys.argv[2]; pv=sys.argv[3] if len(sys.argv)>3 else 'review.md'
ticket,mode=CFG[cfg.split('_')[0]]
prompt=open(f'{R}/prompt/{pv}').read()
ids=[]
for f in sorted(glob.glob(R+'/set/*/item.json')):
    j=json.load(open(f))
    if j['split']!=split: continue
    i=j['id']; ids.append(i); tree=f'{R}/tree/{i}'
    if mode=='run':
        tree=f'{R}/runtree/{cfg}/{i}'
        if not os.path.exists(tree):
            os.makedirs(os.path.dirname(tree),exist_ok=True); subprocess.run(['cp','-r',f'{R}/tree/{i}',tree],check=True)
    out=f'{R}/out/{cfg}/{i}.json'; os.makedirs(os.path.dirname(out),exist_ok=True)
    p=[prompt.strip(),'']
    if ticket: p+=['## Ticket',j['ticket'],'',"## Author's claim",j['claim'],'']
    else: p+=['## Ticket','(No ticket is available for this change. Review the change on its own merits; skip check 1 and judge scope by whether the diff is one coherent piece of work.)','']
    p+=['## The change','Lock files, package metadata (pyproject, version bumps), catalogs, ledgers and generated files were left out of this diff on purpose and are handled elsewhere; do not report their absence.',f'The diff is in the file `{R}/pub/{i}.patch`. Read all of it.']
    if mode=='diff':
        p+=['You may read ONLY that one file. Do not open any other file and do not run any command other than reading it.']
    elif mode=='read':
        p+=[f'The repository with the change applied is at `{tree}` (the change is uncommitted there, so `git diff` in that folder shows it too).',
            f'You may read and search files inside `{tree}` to check callers and context. You must NOT execute code: no tests, no python, no scripts. You must not read anything outside `{tree}` and the patch file.']
    else:
        tc=j['test_command'].replace('$PWD',tree)
        p+=[f'The repository with the change applied is at `{tree}` (the change is uncommitted there, so `git diff` in that folder shows it too).',
            f'You may read and search files inside `{tree}`, and you MAY execute code there: run the tests, and write and run small throwaway scripts or tests to check a suspicion (delete them afterwards; do not alter the change). Run everything from `{tree}`. The relevant tests are run with:',
            '```',f'cd {tree} && {tc}','```',
            f'You must not read, write or delete anything outside `{tree}` and the patch file (the python interpreter in the command is fine to use). No network. Spend at most about five minutes on running things: the tests finish in seconds, and if a command hangs, stop it and go on.']
    p+=['','## Where to put the result',f'Write the JSON object to the file `{out}` (use the Write tool). Then reply with the single word `ok`.']
    os.makedirs(f'{R}/job/{cfg}',exist_ok=True); open(f'{R}/job/{cfg}/{i}.md','w').write('\n'.join(p)+'\n')
print(cfg,' '.join(ids))
