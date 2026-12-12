"""Ad-hoc end-to-end eval through the real entrypoint: accuracy, tokens and latency.

    cd app/agent && uv run python ../../scripts/eval_llm.py [--split tune]

For the gated improvement loop (fixed splits, baseline, history) use scripts/loop.py.
"""

import argparse
import asyncio

import evalkit
import main


async def run() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["tune", "validation", "test"], default="tune")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--model", help="override the Bedrock model id, e.g. global.anthropic.claude-opus-5-5")
    parser.add_argument("--effort", choices=["low", "medium", "high"], help="output_config.effort")
    args = parser.parse_args()

    if args.model or args.effort:
        from strands.models import CacheConfig
        from strands.models.bedrock import BedrockModel

        extra = {"additional_request_fields": {"output_config": {"effort": args.effort}}} if args.effort else {}
        main._model = BedrockModel(model_id=args.model or main.load_model().config["model_id"],
                                   cache_config=CacheConfig(tools_ttl=True, messages_ttl=False), **extra)

    rows = await evalkit.evaluate(evalkit.split_cases(args.split), args.concurrency)
    if args.verbose:
        for r in rows:
            print(f"  {r['unit']:14} f1={r['f1']:.2f} soft={r['soft']:.2f} pred={len(r['pred']):2} gold={len(r['gold']):2} {r['latency']:5.1f}s")
    s = evalkit.summarize(rows, evalkit.model_id())
    print(
        f"cases={s['cases']} mean_f1={s['mean_f1']:.3f} mean_soft={s['mean_soft']:.3f} "
        f"soft>=0.8={s['passes']}/{s['cases']}\n"
        f"model_calls={s['model_calls']} avg_in_tokens={s['avg_in_tokens']} avg_out_tokens={s['avg_out_tokens']} "
        f"latency p50={s['latency_p50']:.1f}s max={s['latency_max']:.1f}s"
    )


if __name__ == "__main__":
    asyncio.run(run())
