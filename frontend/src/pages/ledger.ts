import { useEffect, useState } from 'react';

export function useLive<T>(path:string) {
  const [saved,set] = useState<{path:string;data:T}>();
  const [error,fail] = useState('');
  useEffect(()=>{
    const ctrl = new AbortController();
    let busy=false;
    async function load(){
      if (busy || document.hidden) return;
      busy=true;
      try {
        const r = await fetch('/api/track-record/'+path,{signal:ctrl.signal,cache:'no-store'});
        if (!r.ok) throw Error(String(r.status));
        const data = await r.json() as T;
        if (!ctrl.signal.aborted) {set({path,data});fail('');}
      } catch { if(!ctrl.signal.aborted) fail('Could not refresh the ledger. Retrying in one minute.'); }
      finally {busy=false;}
    }
    void load();
    const timer = setInterval(load,60000);
    document.addEventListener('visibilitychange',load);
    return ()=>{ctrl.abort();clearInterval(timer);document.removeEventListener('visibilitychange',load);};
  },[path]);
  return {data:saved?.path===path?saved.data:null,error};
}
