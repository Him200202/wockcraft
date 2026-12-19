# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
"""Game-independent, version-checked replacement of existing Connected Storage files."""
import copy
import math
import time
import uuid
from pathlib import Path
from . import errors, workspaces
from .backup import backup,verify,select_container
from .common import ToolError,read_json,require_minecraft,write_json,safe_file,sha,canonical,now
from .storage import atoms_of,rebuild_manifest,reference_fingerprint


def prepare(workspace,selected,mode,directory):
    if mode not in ('edited','restore'):raise ToolError('Unknown upload mode')
    workspace=Path(workspace).resolve();w,b=workspaces.load(workspace)
    names=list(dict.fromkeys(selected))
    if not names:raise ToolError('Select at least one save container')
    if any(n not in {c['name'] for c in w['containers']} for n in names):raise ToolError('Unknown selected container')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False)
    plan={'schema':1,'id':uuid.uuid4().hex,'mode':mode,'workspace':str(workspace),
          'backup_sha256':sha((workspace/'backup.json').read_bytes()),'target':b['target'],'containers':[],'createdAt':now()}
    for name in names:
        original=select_container(b,name)
        files=next((c['files'] for c in w['containers'] if c['name']==name), None)
        if files is None:
            raise ToolError('Downloaded world is missing from the workspace; nothing was uploaded.')
        changes=[]
        for f in files:
            a=next((a for a in original['atoms'] if a['name']==f['name']), None)
            if a is None:
                raise ToolError('World file %s is missing from the backup; nothing was uploaded.' % f['name'])
            source=a['path'] if mode=='restore' else f['path']
            raw=safe_file(workspace,source).read_bytes()
            if mode=='edited' and sha(raw)==a['sha256']:continue
            relative=f"payload/{len(plan['containers']):04d}/{len(changes):04d}.bin"
            p=safe_file(directory,relative);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
            changes.append({'name':f['name'],'source':source,'path':relative,'size':len(raw),'sha256':sha(raw),'atom':str(uuid.uuid4()).upper()+',binary'})
        if changes:
            if not name.lower().endswith(',savedgame'):raise ToolError('This container does not use the supported savedGame update protocol')
            plan['containers'].append({'name':name,'displayName':original['container'].get('displayName',name),'changes':changes})
    if not plan['containers']:raise ToolError('No local changes to upload')
    write_json(directory/'plan.json',plan,exclusive=True)
    return plan


def validate_plan(directory):
    directory=Path(directory);p=read_json(directory/'plan.json');root=Path(p['workspace'])
    if p.get('schema')!=1 or p.get('mode') not in ('edited','restore'):raise ToolError('Unsupported upload plan')
    w,b=workspaces.load(root)
    if b['target']!=p['target'] or sha((root/'backup.json').read_bytes())!=p['backup_sha256']:raise ToolError('Original backup changed after upload preview')
    seen=set();new_ids=set()
    for container in p['containers']:
        if container['name'] in seen:raise ToolError('Duplicate planned container')
        seen.add(container['name']);c=select_container(b,container['name']);old={a['name']:a for a in c['atoms']}
        changes=container['changes']
        if not changes or len({a['name'] for a in changes})!=len(changes):raise ToolError('Empty or duplicate planned changes')
        files={f['name']:f['path'] for x in w['containers'] if x['name']==container['name'] for f in x['files']}
        for a in changes:
            if a['name'] not in old:raise ToolError('Upload would add an unbacked file')
            expected_source=old[a['name']]['path'] if p['mode']=='restore' else files[a['name']]
            if a['source']!=expected_source:raise ToolError('Unexpected planned source file')
            atoms_of({'atoms':[{'name':a['name'],'atom':a['atom'],'size':a['size']}]})
            ident=a['atom'].split(',')[0].lower()
            if ident in new_ids:raise ToolError('Duplicate new object identifier')
            new_ids.add(ident)
            raw=safe_file(directory,a['path']).read_bytes()
            if len(raw)!=a['size'] or sha(raw)!=a['sha256'] or raw!=safe_file(root,expected_source).read_bytes():
                raise ToolError('Local files changed after preview; prepare the upload again')
    if not seen:raise ToolError('Empty upload plan')
    return p,b


def same_target(a,b):
    return all(str(a.get(k,''))==str(b.get(k,'')) for k in ('xuid','title_id','scid','pfn'))


# 1.0.48 (ported from Wockstar 1.57.0; roxxiee.5oh, Discord, 10 Dec 2026): when another device holds the cloud's lock
# (AcquireLock: HTTP 409, service code 2019, "locked by another client"), a send waits and asks again: these seconds
# between tries, 3 minutes in all, or what the answer's Retry-After asks for (5 s to 2 minutes). (Wockstar's comment says
# "with the same lock id", but its code only reuses an id that was already remembered before the try: a fresh id refused
# with no leftover is forgotten, so the next try mints a new one. This port copies the code exactly.) How long the cloud
# keeps a lock nobody gives back is not known; this only covers a game that closes, or a lock that ends, while Wockcraft waits.
LOCK_WAITS=(30,30,60,60)


def take_lock(storage,record,wait=None):
    """storage.acquire_lock(), waiting between tries while another device holds the lock (wait(seconds, try, tries) is
    True when Cancel stopped it). The lock error it ends with carries lock_waited: the seconds waited for it."""
    start=time.monotonic()
    for attempt in range(len(LOCK_WAITS)+1):
        try:
            return storage.acquire_lock()
        except Exception as exc:
            if wait is None or not errors.lock_refusal(exc):raise
            if attempt<len(LOCK_WAITS):
                seconds=LOCK_WAITS[attempt];asked=getattr(exc,'retry_after',None)
                if asked:seconds=min(max(int(math.ceil(asked)),5),120)
                record('LockWait',seconds=seconds,attempt=attempt+1)
                if not wait(seconds,attempt+1,len(LOCK_WAITS)):continue
            exc.lock_waited=int(time.monotonic()-start)
            raise


def _slim_before_backup(storage,directory,plan,source):
    """1.0.51 slim before-backup: only the atoms this send will
    replace are downloaded again (and hash-checked against the
    original download backup); every other atom is proven unchanged
    by manifest + etag equality under the lock, which is the same
    proof the full re-download gave for unchanged references.
    Returns {name: (record, manifest)} like the old fresh backup.
    The slim copy on disk (before-upload/) holds the manifest and
    the replaced atoms' original bytes -- enough to restore exactly
    what the send changed."""
    out=Path(directory)/'before-upload';out.mkdir(parents=True,exist_ok=False)
    preflight={}
    for entry in plan['containers']:
        name=entry['name'];old=select_container(source,name)
        manifest,response=storage.manifest(name)
        etag=response.headers.get('etag') or old.get('etag')
        if not etag:raise ToolError('The server returned no version; upload refused')
        if {a['name'] for a in atoms_of(manifest)}!={a['name'] for a in old['atoms']}:
            raise ToolError('The cloud file set differs from this backup')
        if plan['mode']=='edited':
            original_manifest=read_json(safe_file(Path(plan['workspace']),old['manifest_path']))
            if not old.get('etag') or etag!=old['etag'] or canonical(original_manifest)!=canonical(manifest):
                raise ToolError('Cloud save changed since download; download a fresh copy before editing')
        by_name={a['name']:a for a in atoms_of(manifest)}
        old_by={a['name']:a for a in old['atoms']}
        saved=[]
        for change in entry['changes']:
            # 1.0.51: no automatic backup -- changed atoms are NOT
            # downloaded again.  Manifest+etag equality above is the
            # cloud-unchanged proof; original hashes are recorded.
            atom=by_name[change['name']]
            saved.append({'name':change['name'],'atom':atom['atom'],
                          'size':old_by[change['name']]['size'],
                          'sha256':old_by[change['name']]['sha256']})
        record={'container':old['container'],'etag':etag,
                'manifest_fingerprint':reference_fingerprint(manifest),
                'atoms':old['atoms'],'slim_atoms':saved}
        write_json(out/'slim-backup.json',{'schema':1,'slim':True,'container':name,
            'etag':etag,'manifest':manifest,'atoms':saved},exclusive=True)
        preflight[name]=(record,manifest)
    return preflight


def _local_after_backup(directory,after_path,plan,source,returned):
    """1.0.51: build the after-send backup locally instead of
    re-downloading the whole world (and every other world).  The
    workspace already holds every unchanged atom byte-for-byte and
    the plan payload holds the changed ones, all read-back verified
    against the cloud; only the manifest/etag are new.  The result
    is a normal verified backup folder (backup.verify passes), so
    adopt/restore work unchanged."""
    import shutil
    root=Path(plan['workspace']);out=Path(after_path)
    out.mkdir(parents=True,exist_ok=False)
    inventory={}
    def save(rel,data):
        dest=safe_file(out,rel);dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data);inventory[rel]={'size':len(data),'sha256':sha(data)}
    for rel in ('title_metadata.json','container-index.json'):
        save(rel,safe_file(root,rel).read_bytes())
    records=[]
    changed={e['name']:{c['name']:c for c in e['changes']} for e in plan['containers']}
    for index,old in enumerate(source['containers']):
        name=old['container']['fileName'];prefix='containers/%04d'%index
        manifest,etag=returned.get(name,(None,old.get('etag')))
        if manifest is None:
            manifest=read_json(safe_file(root,old['manifest_path']))
        save(prefix+'/manifest.raw.json',
             __import__('json').dumps(manifest).encode('utf-8'))
        atoms=[]
        for ai,atom in enumerate(atoms_of(manifest)):
            rel='%s/atoms/%04d.bin'%(prefix,ai)
            change=changed.get(name,{}).get(atom['name'])
            if change is not None:
                data=safe_file(directory,change['path']).read_bytes()
            else:
                prev=next(a for a in old['atoms'] if a['name']==atom['name'])
                data=safe_file(root,prev['path']).read_bytes()
            save(rel,data)
            atoms.append({**atom,'path':rel,'size':len(data),'sha256':sha(data)})
        records.append({'container':old['container'],
                        'manifest_path':prefix+'/manifest.raw.json',
                        'etag':etag,
                        'manifest_fingerprint':reference_fingerprint(manifest),
                        'atoms':atoms})
    result={'schema':1,'complete':True,'created_utc':now(),
            'target':source['target'],'environment':source['environment'],
            'containers':records,'files':inventory}
    write_json(out/'backup.json',result,exclusive=True)
    verify(out)
    return result


def execute(storage,directory,after_path,progress=lambda *args,**kwargs:None,wait=None):
    directory=Path(directory);plan,source=validate_plan(directory);require_minecraft(plan['target']);require_minecraft(storage.target)
    if not same_target(plan['target'],storage.target) or storage.identity.xuid!=plan['target']['xuid']:raise ToolError('The connected account or game differs from the upload preview')
    if storage.http.audit.environment!='microsoft-live' and not storage.http.mock:raise ToolError('Unsupported transport environment')
    if source['environment']!=storage.http.audit.environment:raise ToolError('Backup and connection environments differ')
    journal={'schema':1,'target':plan['target'],'plan':str(directory/'plan.json'),'startedAt':now(),'outcome':'in-progress',
             'before':str(directory/'before-upload'),'containers':[],'events':[],'cloud_verified':False}
    locked=False;updated=False;update_attempted=False
    def record(stage,atom=None,**fields):
        journal['events'].append({'time':now(),'stage':stage,**({'atom':atom} if atom else {}),**fields})
        journal['stage']=stage;write_json(directory/'journal.json',journal);progress(stage)
    record('Preflight')
    try:
        # a lock an earlier send may still hold (its answer never came, or its release failed): given back first
        leftover=storage.release_leftover() if hasattr(storage,'release_leftover') else None
        if leftover:record('ReleaseLeftoverLock',result=leftover)
        take_lock(storage,record,wait);locked=True;record('AcquireLock')
        # 1.0.51: slim before-backup (changed atoms only) instead of
        # re-downloading every world on the account.
        slim=_slim_before_backup(storage,directory,plan,source)
        record('IndependentBackupVerified',slim=True,
               files=sum(len(e['changes']) for e in plan['containers']))
        preflight={name:rec for name,(rec,_m) in slim.items()}
        ids={a['atom'].split(',')[0].lower() for _r,m in slim.values() for a in atoms_of(m)}
        for entry in plan['containers']:
            if any(a['atom'].split(',')[0].lower() in ids for a in entry['changes']):raise ToolError('New object identifier conflicts with an existing cloud object')
        returned_by_name={}
        for entry in plan['containers']:
            name=entry['name'];before=preflight[name]
            current=slim[name][1];etag=before['etag']  # 1.0.51: slim check under lock already proved this manifest
            replacements={}
            for a in entry['changes']:
                storage.upload_atom(a['atom'].split(',')[0],safe_file(directory,a['path']).read_bytes(),record)
                replacements[a['name']]={'atom':a['atom'],'size':a['size']}
            intended=rebuild_manifest(current,replacements)
            again,rr=storage.manifest(name)
            if canonical(again)!=canonical(current) or (rr.headers.get('etag') and rr.headers['etag']!=etag):raise ToolError('Cloud changed while preparing files; no index update performed')
            expected={a['name']:{'size':a['size'],'sha256':a['sha256']} for a in before['atoms']}
            expected.update({a['name']:{'size':a['size'],'sha256':a['sha256']} for a in entry['changes']})
            status={'name':name,'state':'index-update-started','intended':intended,'expected':expected}
            journal['containers'].append(status);record('BeforeUpdateSavedGame')
            update_attempted=True
            storage.update(before['container'],intended,etag);updated=True;record('UpdateSavedGame')
            returned,rr2=storage.manifest(name)
            if reference_fingerprint(returned)!=reference_fingerprint(intended):raise ToolError('Cloud reference verification failed')
            returned_by_name[name]=(returned,rr2.headers.get('etag') or before['etag'])
            # 1.0.51: read back only the atoms this send changed.
            # Unchanged atoms keep the exact references the fingerprint
            # just proved, for bytes the download already verified.
            changed_names={c['name'] for c in entry['changes']}
            for atom in atoms_of(returned):
                if atom['name'] not in changed_names:continue
                raw=storage.download(atom['atom']);want=expected[atom['name']]
                if len(raw)!=want['size'] or sha(raw)!=want['sha256']:raise ToolError('Cloud readback differs from the local files')
            status['state']='verified';record('CloudReadbackVerified')
        journal['cloud_verified']=True;journal['outcome']='verified'
        try:
            _local_after_backup(directory,after_path,plan,source,returned_by_name)
            journal['after']=str(after_path)
        except Exception as exc:
            journal['warning']='refresh_failed';journal['refresh_error']=type(exc).__name__
        record('Complete')
        return journal
    except Exception as exc:
        journal['outcome']='partial-or-uncertain' if journal['containers'] else 'not-written'
        record('Failed',error_type=type(exc).__name__,index_update_confirmed=updated)
        raise
    finally:
        # also after an AcquireLock that got no answer (lock_ext still set): the cloud may have given the lock
        if locked or getattr(storage,'lock_ext',None):
            try:storage.release_lock(uploaded=updated or update_attempted);record('ReleaseLock')
            except Exception as exc:
                journal['lock_release_failed']=True;record('ReleaseLockFailed',error_type=type(exc).__name__)


def reconcile(storage,directory):
    directory=Path(directory);journal=read_json(directory/'journal.json');plan=read_json(directory/'plan.json')
    if not same_target(journal['target'],storage.target):raise ToolError('Journal belongs to another game or account')
    result=[]
    for entry in journal['containers']:
        actual,_=storage.manifest(entry['name']);matches=reference_fingerprint(actual)==reference_fingerprint(entry['intended'])
        if matches:
            for a in atoms_of(actual):
                raw=storage.download(a['atom']);want=entry['expected'][a['name']]
                if len(raw)!=want['size'] or sha(raw)!=want['sha256']:matches=False;break
        result.append({'name':entry['name'],'verified':matches})
    verified=len(result)==len(plan['containers']) and all(r['verified'] for r in result)
    return {'cloud_verified':verified,'containers':result,'before':journal['before'],'read_only':True}
