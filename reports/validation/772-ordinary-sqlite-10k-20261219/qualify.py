import json, sys, time, tempfile, sqlite3, subprocess
from pathlib import Path
from agentmem_ref.api.surface import AgentMemory
N=10000
profile={"revision":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),"python":sys.version.split()[0],"sqlite":sqlite3.sqlite_version,"profile":"ordinary public SQLite remember/history, midpoint restart, 10k records","semantic_retrieval":"off","recall_control":"off","segments":[]}
with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/"memory.sqlite"
    def open_memory(): return AgentMemory.open(p, semantic_retrieval="off", recall_control="off")
    memory=open_memory()
    started, cpu=time.perf_counter(), time.process_time()
    wall_segment, cpu_segment=started,cpu
    identifiers=[]
    for i in range(N):
        result=memory.remember(f"memory:note-{i}", f"Routine synthetic notebook entry number {i}.")
        if not result.get("committed") or not result.get("receipt") or not result.get("fact_uuid"):
            raise RuntimeError(f"noncommitted ordinary write {i}")
        identifiers.append(result["fact_uuid"])
        if (i+1)%1000==0:
            now,nowcpu=time.perf_counter(),time.process_time()
            profile["segments"].append({"end":i+1,"wall_seconds":round(now-wall_segment,6),"cpu_seconds":round(nowcpu-cpu_segment,6)})
            print(profile["segments"][-1],flush=True)
            wall_segment,cpu_segment=now,nowcpu
        if i+1==N//2:
            t=time.perf_counter()
            memory.close();memory=open_memory()
            profile["midpoint_close_reopen_seconds"]=round(time.perf_counter()-t,6)
            wall_segment,cpu_segment=time.perf_counter(),time.process_time()
    profile["write_wall_seconds"]=round(time.perf_counter()-started,6)
    profile["write_cpu_seconds"]=round(time.process_time()-cpu,6)
    t=time.perf_counter(); memory.close(); memory=open_memory(); profile["final_close_reopen_seconds"]=round(time.perf_counter()-t,6)
    t=time.perf_counter()
    for i,expected in enumerate(identifiers):
        h=memory.history(f"memory:note-{i}")["history"]
        if h["state_version"]!=1 or h["current_fact_uuid"]!=expected or h["tombstoned"]:
            raise RuntimeError(f"invalid reopened history {i}")
    profile["confirmed_after_final_reopen"]=N
    profile["history_check_wall_seconds"]=round(time.perf_counter()-t,6)
    memory.close()
    profile["store_bytes_closed"]=p.stat().st_size
    profile["host_exclusive"]=False
    profile["authority_effect"]="none"
print(json.dumps(profile,sort_keys=True),flush=True)
