"""Observe actual SDK RPCs without logging documents or credentials.

Counts acknowledged document writes and returned/read document responses. Transaction
retries are included. Empty queries have a minimum one-read billing approximation;
Firestore's own usage metrics remain authoritative for billing and index-entry reads.
"""
from collections import Counter
COUNTS=Counter()


def instrument(db):
    api=db._firestore_api
    if getattr(api,'_acenews_metered',False):return
    api._acenews_metered=True
    for name in ('batch_get_documents','run_query'):
        original=getattr(api,name)
        def stream(*args,_original=original,_name=name,**kwargs):
            COUNTS[_name+'_requests']+=1;count=0
            for row in _original(*args,**kwargs):
                if _name=='batch_get_documents' or bool(row.document.name):
                    count+=1;COUNTS['document_reads']+=1
                yield row
            if _name=='run_query' and count==0:COUNTS['empty_query_minimum_reads']+=1
        setattr(api,name,stream)
    original_commit=api.commit
    def commit(*args,**kwargs):
        request=kwargs.get('request',args[0] if args else None)
        writes=request.get('writes',[]) if isinstance(request,dict) else getattr(request,'writes',[])
        result=original_commit(*args,**kwargs)
        COUNTS['commits']+=1;COUNTS['document_writes']+=len(writes)
        return result
    api.commit=commit
