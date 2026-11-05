"""Single-process Actions entrypoint: one shared model per publication job."""
import argparse
import json
import os
from pathlib import Path
import resource
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from security import install_redaction


def main():
    install_redaction()
    p=argparse.ArgumentParser()
    p.add_argument('--mode',choices=['publish','dry-run','backfill-plan','backfill-apply','model-smoke','benchmark','image-check','verify'],default='dry-run')
    p.add_argument('--limit',type=int,default=5)
    p.add_argument('--after',default='')
    p.add_argument('--article-id',default='')
    p.add_argument('--missing-only',action='store_true')
    p.add_argument('--retry-failed',action='store_true')
    p.add_argument('--resume',action='store_true')
    p.add_argument('--revalidate',action='store_true')
    args=p.parse_args()
    if not 1<=args.limit<=50:raise SystemExit('limit must be 1..50')
    if '/' in args.article_id or '/' in args.after:raise SystemExit('invalid document ID')
    started=time.perf_counter()
    os.environ['ACENEWS_MAX_ARTICLES']=str(args.limit)
    os.environ['ACENEWS_PUBLISH']='1' if args.mode=='publish' else '0'
    try:
        if args.mode in ('model-smoke','benchmark'):
            import model_check
            sys.argv=['model_check']+(['--benchmark'] if args.mode=='benchmark' else [])
            model_check.main()
        elif args.mode in ('backfill-plan','backfill-apply'):
            import current_affairs as pipeline
            from backfill import run
            run(pipeline.initialize_firebase(),pipeline.request_gemini_with_fallback,bool(pipeline.GEMINI_API_KEY),
                min(args.limit,25),args.after,args.mode=='backfill-apply',
                article_ids=[args.article_id] if args.article_id else [],missing_only=args.missing_only,
                retry_failed=args.retry_failed,resume=args.resume,revalidate=args.revalidate)
        elif args.mode=='image-check':
            from verify_image_pipeline import main as verify
            verify()
        elif args.mode=='verify':
            from verify_firestore import verify
            verify(args.limit,args.article_id)
        else:
            import current_affairs
            current_affairs.main()
    finally:
        from translation import shared_engine
        data={'mode':args.mode,'elapsed_seconds':time.perf_counter()-started,
              'peak_rss_mib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024 if sys.platform!='darwin' else 1024*1024)}
        if shared_engine.cache_info().currsize:
            engine=shared_engine();data['model']=dict(engine.stats)
            data['model_asset_bytes']=sum(p.stat().st_size for p in Path(engine.snapshot).iterdir() if p.is_file())
        from firestore_metrics import COUNTS
        data['firestore_rpc_counts']=dict(COUNTS)
        path=Path('reports/runtime.json');path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(data,indent=2))
        print('RUNTIME SUMMARY:',json.dumps(data))

if __name__=='__main__':main()
