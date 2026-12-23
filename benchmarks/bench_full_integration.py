"""Repeated integrated workload, consensus scaling, and ANN evaluation."""
import argparse
import json
import random
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from benchmarks.harness import machine_info, summarize, WARMUP, RUNS
from dbms.integrated import IntegratedDatabase
from dbms.dist.integrated import DistributedDatabase
from dbms.dist.ivf import IVF
from dbms.dist.vector import VectorTable
from dbms.semantic import FixtureEmbedder, PretrainedEmbedder, ProductSearch

def repeat(fn):
    for _ in range(WARMUP):
        fn()
    raw = [fn() for _ in range(RUNS)]
    return {**{metric: summarize([row[metric] for row in raw], digits=4)
               for metric in raw[0]}, "raw_runs": raw}

def elapsed(start):
    return (time.perf_counter()-start)*1000

def integrated(n):
    with tempfile.TemporaryDirectory() as root:
        db=IntegratedDatabase(root)
        db.create_table("orders",[("id","int"),("amount","float")])
        db.create_index("orders","id")
        start=time.perf_counter()
        with db.begin() as tx:
            for i in range(n):
                db.insert(tx,"orders",{"id":i,"amount":float(i)})
        write_ms=elapsed(start)
        start=time.perf_counter()
        with db.begin() as tx:
            rows=db.execute(tx,"SELECT id FROM orders WHERE id = ?",[n-1])["rows"]
        query_ms=elapsed(start)
        assert rows==[{"id":n-1}]
        pending=db.begin()
        db.insert(pending,"orders",{"id":n,"amount":0.})
        db.close()
        start=time.perf_counter()
        db=IntegratedDatabase(root)
        recovery_ms=elapsed(start)
        with db.begin() as tx:
            assert db.execute(tx,"SELECT id FROM orders WHERE id = ?",[n])["rows"]==[]
        db.close()
        return dict(write_ms=write_ms, write_rows_per_s=n*1000/write_ms,
                    query_ms=query_ms,recovery_ms=recovery_ms,correct=1)

def distribution(shards):
    with tempfile.TemporaryDirectory() as root:
        db=DistributedDatabase(root,shards=shards)
        start=time.perf_counter()
        for i in range(20):
            assert db.transaction(str(i),{f"order-{i}":i,f"stock-{i}":20-i})=="commit"
        ms=elapsed(start)
        assert db.get("order-19")==19
        shard=db.shard_for("order-19")
        old=db.groups[shard].leader().node_id
        start=time.perf_counter()
        db.isolate(shard,old)
        assert db.get("order-19")==19
        failover_ms=elapsed(start)
        return dict(batch_ms=ms, transactions_per_s=20000/ms, failover_ms=failover_ms, correct=1)

def ann(n,dim,k,probe,selectivity):
    rng=random.Random(2026)
    rows={i:[rng.gauss(0,1) for _ in range(dim)] for i in range(n)}
    queries=[rows[i] for i in rng.sample(range(n),10)]
    allowed=set(range(int(n*selectivity)))
    exact=VectorTable(dim)
    for key in allowed:
        exact.add(key,rows[key])
    tracemalloc.start()
    start=time.perf_counter()
    index=IVF(rows,nlist=8,iterations=3)
    build_ms=elapsed(start)
    _,peak=tracemalloc.get_traced_memory()
    tracemalloc.stop()
    start=time.perf_counter()
    reference=[exact.search(q,k) for q in queries]
    exact_ms=elapsed(start)
    start=time.perf_counter()
    approx=[index.search(q,k,probe,allowed) for q in queries]
    ann_ms=elapsed(start)
    recall=sum(len({i for i,_ in a}&{i for i,_ in b})/len(b)
               for a,b in zip(approx,reference))/len(queries)
    assert all(all(i in allowed for i,_ in hits) for hits in approx)
    size=len(json.dumps({"centroids":index.centroids,"buckets":index.buckets,"vectors":index.rows}).encode())
    return dict(recall_at_k=recall,exact_ms=exact_ms/10,ann_ms=ann_ms/10,
                exact_qps=10000/exact_ms,ann_qps=10000/ann_ms,build_ms=build_ms,
                index_json_bytes=size,peak_build_bytes=peak,correct=1)

def hybrid(model, samples):
    with tempfile.TemporaryDirectory() as root:
        db=IntegratedDatabase(root)
        products=ProductSearch(db,model)
        with db.begin() as tx:
            for sample in samples:
                # Use precomputed embeddings to isolate the build/search cost.
                db.insert(tx,"products",sample)
        with db.begin() as tx:
            start=time.perf_counter()
            exact=products.search(tx,"wireless headphones",where="category = ?",params=["audio"],k=2,approximate=False)
            exact_ms=elapsed(start)
            start=time.perf_counter()
            hits=products.search(tx,"wireless headphones",where="category = ?",params=["audio"],k=2,nprobe=8)
            ivf_ms=elapsed(start)
            assert {i for i,_ in exact}=={i for i,_ in hits}
        db.close()
        return {"exact_e2e_ms":exact_ms,"ivf_e2e_ms":ivf_ms,"correct":1}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--pretrained",action="store_true")
    args=parser.parse_args()
    model=PretrainedEmbedder() if args.pretrained else FixtureEmbedder()
    texts=["Wireless headphones with noise cancellation","Insulated water bottle","Bluetooth earbuds"]*10
    def embeddings():
        start=time.perf_counter()
        for text in texts:
            v=model.encode(text)
            assert len(v)==model.dimension
        return {"embedding_ms_per_record":elapsed(start)/len(texts)}
    catalog=[("Wireless noise cancelling headphones","audio",100),
             ("Bluetooth wireless earbuds","audio",40),("Insulated water bottle","kitchen",12),
             ("Wired mechanical keyboard","computer",60)]
    samples=[dict(id=i+1, description=text, category=cat, price=price,
                  model=model.model, dimension=model.dimension, embedding=json.dumps(list(model.encode(text))))
             for i,(text,cat,price) in enumerate(catalog)]
    sample_path=Path(__file__).parent/"results"/"sample_product_embeddings.json"
    sample_path.write_text(json.dumps(samples,indent=2)+"\n")
    output={"machine":machine_info(), "embedding_model":model.model,"embedding_dimension":model.dimension,
            "embedding":repeat(embeddings), "hybrid":repeat(lambda:hybrid(model,samples)), "integrated":{}, "distributed":{}, "ann":{}}
    for n in (30,120,300):
        output["integrated"][str(n)]=repeat(lambda: integrated(n))
    for s in (1,2,3):
        output["distributed"][str(s)]=repeat(lambda: distribution(s))
    for n,d,k,p,f in [(100,16,5,2,1),(400,16,5,2,1),(400,32,10,2,.25),(400,32,10,8,.25)]:
        output["ann"][f"n={n},d={d},k={k},probe={p},filter={f}"]=repeat(lambda:ann(n,d,k,p,f))
    path=Path(__file__).parent/"results"/"full_integration.json"
    path.write_text(json.dumps(output,indent=2)+"\n")
    print(path)

if __name__=="__main__":
    main()
