#!/usr/bin/env python3
"""Read-only SupoClip production health, job, and OpenRouter balance snapshot.

Run from this checkout using Python 3 with SUPOCLIP_PROD_SSH_HOST set to the
production SSH alias. No purchases, job submissions, or service
changes. API keys are read on the production host and never returned.
"""
import json
import os
import shlex
import subprocess
import sys
import urllib.request

REMOTE = r'''
import asyncio, json, os, subprocess, time, urllib.request
from datetime import datetime, timezone
from sqlalchemy import text
from src.config import get_config
from src.database import get_session_maker
from src.runtime_settings import load_runtime_settings_cache
async def main():
 result={'checked_at':datetime.now(timezone.utc).isoformat()}
 async with get_session_maker()() as db:
  await load_runtime_settings_cache(db)
  rows=await db.execute(text("""
   SELECT id::text,status,progress,error_code,created_at,updated_at
   FROM tasks WHERE created_at > NOW()-INTERVAL '48 hours'
      OR status IN ('pending','queued','processing')
   ORDER BY created_at DESC LIMIT 100
  """))
  result['tasks']=[dict(row) for row in rows.mappings()]
 cfg=get_config()
 result['configuration']={'downloader':cfg.youtube_download_provider,'model':cfg.llm,
   'fallback':getattr(cfg,'openrouter_fallback_model',None)}
 try:
  import redis
  rc=redis.Redis(host=cfg.redis_host,port=cfg.redis_port,password=cfg.redis_password,
    decode_responses=True,socket_connect_timeout=2,socket_timeout=2)
  prefix=os.environ.get('YOUTUBE_PROXY_TRIAL_PREFIX','').strip()
  if not prefix:
   keys=rc.keys('supoclip:proxy:*:events')
   prefix=keys[0][:-len(':events')] if keys else ''
  if prefix:
   cooldowns={p:bool(rc.get(f'{prefix}:cooldown:{p}')) for p in ('geonode','dataimpulse')}
   cutoff=time.time()-86400
   stats={'geonode':{'success':0,'fail':0},'dataimpulse':{'success':0,'fail':0}}
   for raw in rc.lrange(f'{prefix}:events',-5000,-1):
    try:ev=json.loads(raw)
    except Exception:continue
    if ev.get('event')=='provider_call' and float(ev.get('timestamp') or 0)>=cutoff:
     p=ev.get('provider')
     if p in stats:stats[p]['success' if ev.get('success') else 'fail']+=1
   result['proxy_health']={'prefix':prefix,'cooldowns':cooldowns,'calls_24h':stats}
 except Exception as error:result['proxy_health']={'error_type':type(error).__name__}
 try:
  with urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=15) as response:
   result['backend_health']=json.load(response)
 except Exception as error: result['backend_health']={'error_type':type(error).__name__}
 try:
  with urllib.request.urlopen('http://127.0.0.1:8000/health/storage',timeout=15) as response:
   result['storage_health']=json.load(response)
 except urllib.error.HTTPError as error:
  result['storage_health']={'http_status':error.code}
  try:result['storage_health']['details']=json.load(error)
  except (ValueError, OSError):pass
 except Exception as error:result['storage_health']={'error_type':type(error).__name__}
 if cfg.openrouter_api_key and (cfg.llm or '').startswith('openrouter:'):
  result['openrouter']={}
  for route in ['key','credits']:
   request=urllib.request.Request('https://openrouter.ai/api/v1/'+route,
     headers={'Authorization':'Bearer '+cfg.openrouter_api_key})
   try:
    with urllib.request.urlopen(request,timeout=20) as response:data=json.load(response)['data']
    fields=['limit','limit_remaining','usage','is_free_tier'] if route=='key' else ['total_credits','total_usage']
    result['openrouter'][route]={k:data.get(k) for k in fields}
   except Exception as error:result['openrouter'][route]={'error_type':type(error).__name__}
 print(json.dumps(result,default=str))
asyncio.run(main())
'''

def main():
    HOST=os.environ.get('SUPOCLIP_PROD_SSH_HOST','').strip()
    if not HOST:
        sys.exit('Set SUPOCLIP_PROD_SSH_HOST to the SSH alias or host of the production server.')
    snapshot={}
    try:
        with urllib.request.urlopen('https://www.supoclip.com/',timeout=20) as response:
            snapshot['public_site_status']=response.status
    except Exception as error:
        snapshot['public_site_error']=type(error).__name__
    find_api=(
        "docker ps --filter status=running --filter name=supoclip-api-r- --format '{{.Names}}' | head -n 1"
    )
    container='supoclip-backend'
    try:
        found=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15',HOST,find_api],
            check=True,capture_output=True,text=True,timeout=25).stdout.strip()
        if found:
            container=found
    except Exception:
        pass
    command=f'docker exec {shlex.quote(container)} /app/.venv/bin/python -c '+shlex.quote(REMOTE)
    try:
        response=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15',HOST,command],
            check=True,capture_output=True,text=True,timeout=90)
        snapshot['production']=json.loads(response.stdout)
    except Exception as error:
        snapshot['production_error']=type(error).__name__
    try:
        response=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=15',HOST,
            'docker ps -a --filter name=supoclip --format '+shlex.quote('{{.Names}}: {{.Status}}')],
            check=True,capture_output=True,text=True,timeout=25)
        snapshot['containers']=response.stdout.strip().splitlines()
    except Exception as error:
        snapshot['container_check_error']=type(error).__name__
    print(json.dumps(snapshot,indent=2))

if __name__=='__main__':main()
