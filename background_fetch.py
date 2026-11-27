"""Bounded per-key background work, shared across repeated page renders."""
import threading
from concurrent.futures import ThreadPoolExecutor,wait
_lock=threading.Lock()
_pools={}
_jobs={}
def collect(group,items,fn,args,timeout=2):
 with _lock:
  pool=_pools.setdefault(group,ThreadPoolExecutor(max_workers=8))
  selected={}
  for item in items:
   key=(group,item.code);job=_jobs.get(key)
   # Consume finished work once, then permit the next render to schedule again.
   if job is None:job=pool.submit(fn,*args(item));_jobs[key]=job
   selected[key]=job
 wait(list(selected.values()),timeout=timeout)
 result={}
 with _lock:
  for key,job in selected.items():
   if job.done():
    try:result[key[1]]=job.result()
    except Exception:pass
    if _jobs.get(key) is job:del _jobs[key]
 return result
