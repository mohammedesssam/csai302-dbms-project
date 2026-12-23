"""Stronger integration demo. Use --pretrained to run real MiniLM inference."""
import argparse
import tempfile
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dbms.integrated import IntegratedDatabase
from dbms.dist.integrated import DistributedDatabase
from dbms.semantic import ProductSearch, FixtureEmbedder, PretrainedEmbedder

def run(root, embedder):
    local=Path(root)/"local"
    db=IntegratedDatabase(local)
    db.create_table("inventory",[("product","int"),("stock","int")])
    db.create_table("orders",[("id","int"),("product","int"),("quantity","int")],"columnar")
    db.create_index("inventory","product")
    products=ProductSearch(db,embedder)
    with db.begin() as tx:
        rid=db.insert(tx,"inventory",{"product":101,"stock":10})
        products.add(tx,101,"Wireless noise cancelling headphones","audio",100)
        products.add(tx,102,"Bluetooth wireless earbuds","audio",40)
        products.add(tx,103,"Insulated water bottle","kitchen",12)
    with db.begin() as tx:
        db.insert(tx,"orders",{"id":9001,"product":101,"quantity":2})
        db.update(tx,"inventory",rid,{"stock":8})
    sql="SELECT o.id, o.quantity, i.stock FROM orders o JOIN inventory i ON o.product = i.product"
    with db.begin() as tx:
        result=db.execute(tx,sql)
        print("[ok] transactional paged JOIN:",result["rows"],result["plan"]["access_path"])
        print("[ok] hybrid:",products.search(tx,"wireless headphones",where="category = ? AND price < ?",params=["audio",120]))
    pending=db.begin()
    db.insert(pending,"orders",{"id":9002,"product":101,"quantity":1})
    db.update(pending,"inventory",rid,{"stock":7})
    db.close()
    db=IntegratedDatabase(local)
    with db.begin() as tx:
        recovered=db.execute(tx,sql)["rows"]
        assert recovered==result["rows"]
        print("[ok] recovered SQL:",recovered)
    db.close()
    dist=DistributedDatabase(Path(root)/"distributed")
    inventory="inventory-101"
    order=next(f"order-{i}" for i in range(9001,9100)
               if dist.shard_for(f"order-{i}")!=dist.shard_for(inventory))
    assert dist.transaction("purchase",{order:9001,inventory:8})=="commit"
    shard=dist.shard_for(inventory)
    old=dist.groups[shard].leader().node_id
    dist.isolate(shard,old)
    new=dist.groups[shard].leader().node_id
    assert new!=old and dist.get(inventory)==8
    print("[ok] cross-shard 2PC and Raft failover:",old,"->",new)
    dist.heal(shard)
    dist.groups[shard].fail_prepare=True
    assert dist.transaction("rejected",{order:0,inventory:0})=="abort"
    assert (dist.get(order),dist.get(inventory))==(9001,8)
    print("[ok] rejected cross-shard transaction leaves both values intact")
    print("Embedding model:",embedder.model)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--pretrained",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        run(root,PretrainedEmbedder() if args.pretrained else FixtureEmbedder())
