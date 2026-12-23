import tempfile
import unittest
from dbms.integrated import IntegratedDatabase
from dbms.tx import READ_COMMITTED, REPEATABLE_READ
from dbms.dist.integrated import DistributedDatabase, Unavailable
from dbms.semantic import ProductSearch, FixtureEmbedder


class IntegratedTests(unittest.TestCase):
    def test_order_sql_join_and_recovery(self):
        with tempfile.TemporaryDirectory() as path:
            db = IntegratedDatabase(path)
            db.create_table("inventory", [("id","int"), ("stock","int")])
            db.create_table("orders", [("id","int"), ("product","int")], "columnar")
            db.create_index("inventory","id")
            with db.begin() as tx:
                rid=db.insert(tx,"inventory",{"id":7,"stock":10})
            old=db.begin(REPEATABLE_READ)
            with db.begin() as tx:
                db.insert(tx,"orders",{"id":1,"product":7})
                db.update(tx,"inventory",rid,{"stock":9})
                db.update(tx,"inventory",rid,{"stock":8})
                self.assertEqual(db.execute(tx,"SELECT stock FROM inventory")["rows"],[{"stock":8}])
            self.assertEqual(db.execute(old,"SELECT stock FROM inventory")["rows"],[{"stock":10}])
            old.abort()
            interrupted=db.begin()
            db.insert(interrupted,"orders",{"id":2,"product":7})
            db.update(interrupted,"inventory",rid,{"stock":0})
            db.close()
            db=IntegratedDatabase(path)
            with db.begin() as tx:
                rows=db.execute(tx,"SELECT o.id, i.stock FROM orders o JOIN inventory i ON o.product = i.id")["rows"]
                self.assertEqual(len(rows),1)
                self.assertIn(8, rows[0].values())
                self.assertIn(1, rows[0].values())
                self.assertEqual(db.indexes[("inventory","id")],"btree")
                self.assertEqual(db.execute(tx,"SELECT stock FROM inventory WHERE id = ?",[7])["rows"],[{"stock":8}])
            db.close()

    def test_distributed_quorum_and_restart(self):
        with tempfile.TemporaryDirectory() as path:
            db=DistributedDatabase(path)
            a,b=next((a,b) for a in map(str,range(10)) for b in map(str,range(10))
                     if db.shard_for(a)!=db.shard_for(b))
            self.assertEqual(db.transaction("first",{a:10,b:20}),"commit")
            group=db.groups[db.shard_for(a)]
            leader=group.leader().node_id
            db.isolate(db.shard_for(a),leader)
            self.assertNotEqual(group.leader().node_id,leader)
            self.assertEqual(db.transaction("second",{a:9,b:21}),"commit")
            db.heal(db.shard_for(a))
            group.fail_prepare=True
            self.assertEqual(db.transaction("refuse",{a:0,b:0}),"abort")
            self.assertEqual((db.get(a),db.get(b)),(9,21))
            recovered=DistributedDatabase(path)
            self.assertEqual((recovered.get(a),recovered.get(b)),(9,21))

    def test_quorum_loss_aborts_cross_shard_transaction(self):
        with tempfile.TemporaryDirectory() as path:
            db=DistributedDatabase(path)
            self.assertEqual(db.transaction("first",{"a":5,"b":7}),"commit")
            group=db.groups[db.shard_for("a")]
            names=list(group.cluster.nodes)
            for i,left in enumerate(names):
                for right in names[i+1:]:
                    group.cluster.block(left,right)
            self.assertEqual(db.transaction("failed",{"a":0,"b":0}),"abort")
            db.heal(db.shard_for("a"))
            self.assertEqual((db.get("a"),db.get("b")),(5,7))

    def test_torn_wal_tail_allows_further_commits(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as path:
            db=IntegratedDatabase(path)
            db.create_table("orders",[("id","int")])
            with db.begin() as tx:
                db.insert(tx,"orders",{"id":1})
            db.close()
            with (Path(path)/"wal"/"wal.log").open("ab") as f:
                f.write(b"torn")
            db=IntegratedDatabase(path)
            with db.begin() as tx:
                db.insert(tx,"orders",{"id":2})
            db.close()
            db=IntegratedDatabase(path)
            with db.begin() as tx:
                self.assertEqual(db.execute(tx,"SELECT id FROM orders ORDER BY id")["rows"],[{"id":1},{"id":2}])
            db.close()

    def test_hybrid_recovery_update_delete(self):
        with tempfile.TemporaryDirectory() as path:
            db=IntegratedDatabase(path)
            p=ProductSearch(db,FixtureEmbedder())
            with db.begin() as tx:
                a=p.add(tx,1,"wireless headphones","audio",100)
                b=p.add(tx,2,"wireless noise headphones","audio",300)
                p.add(tx,3,"water bottle","kitchen",10)
            with db.begin() as tx:
                for approx in (True,False):
                    hits=p.search(tx,"wireless headphones",where="category = ? AND price < ?",
                                  params=["audio",200],approximate=approx)
                    self.assertEqual([k for k,_ in hits],[1])
                p.update(tx,a,"water bottle",category="kitchen")
                p.delete(tx,b)
            pending=db.begin()
            p.add(pending,4,"wireless headphones","audio",100)
            db.close()
            db=IntegratedDatabase(path)
            p=ProductSearch(db,FixtureEmbedder())
            with db.begin() as tx:
                self.assertEqual(p.search(tx,"headphones",where="category = ?",params=["audio"]),[])
                self.assertAlmostEqual(p.search(tx,"water bottle",k=2)[0][1],1.0)
            db.close()

if __name__ == "__main__":
    unittest.main()
