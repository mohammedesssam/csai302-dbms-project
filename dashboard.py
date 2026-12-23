"""Streamlit presentation dashboard for the CSAI302 Retail DBMS.

Run from the project root: python -m streamlit run dashboard.py
"""
from pathlib import Path
import streamlit as st
import pandas as pd

import dashboard_backend as live

ROOT=Path(__file__).resolve().parent
st.set_page_config(page_title="Retail DBMS | Live demo", page_icon="🗄️", layout="wide")
st.markdown("""
<style>
:root { --ink:#173449; --accent:#0c7c80; }
.stApp { background:linear-gradient(150deg,#f6f9fb 0%,#edf5f5 100%); }
[data-testid="stSidebar"] { background:#112d3c; }
[data-testid="stSidebar"] * { color:#eff7f8; }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p { color:#a8c4cf; }
[data-testid="stSidebar"] [role="radiogroup"] label { padding:6px 0; }
[data-testid="stSidebar"] [data-testid="stRadio"] label p { color:#f4fbfc; }
[data-testid="stMetric"] { background:white; padding:16px 18px; border:1px solid #d9e7e8;
 border-radius:12px; box-shadow:0 3px 15px #153f4810;}
[data-testid="stMetricLabel"] { color:#4c6975; }
[data-testid="stMetricValue"] { color:#173449; }
[data-testid="stDataFrame"] { border:1px solid #dde8e9; border-radius:10px; }
h1,h2,h3 { color:#173449; letter-spacing:-0.025em; }
.stButton button[kind="primary"], .stFormSubmitButton button[kind="primary"] {
 background:#06777b; border-color:#06777b; color:white; font-weight:600; }
.block-container { padding-top:2rem; padding-bottom:4rem; max-width:1300px; }
.hero { padding:26px 30px; border-radius:18px; background:linear-gradient(110deg,#102f40,#12646b);
 color:#f3fafa; margin-bottom:22px; box-shadow:0 8px 28px #163f4d20; }
.hero h1 {color:#ffffff; margin:0 0 8px; font-size:36px; line-height:1.15; }
.hero p { margin:0; color:#d0e9e9; font-size:16px; }
.hero .kicker {color:#8fe0d3; font-size:12px; font-weight:700; letter-spacing:.12em; margin-bottom:10px;}
</style>
""",unsafe_allow_html=True)

PAGES=["Overview","M1 · Storage","M2 · Indexing","M3 · SQL engine","M4 · Transactions",
       "M5 · Distributed","M7 · Product search","Benchmarks"]
with st.sidebar:
    st.markdown("## Retail DBMS")
    st.caption("CSAI302 · Zewail City")
    page=st.radio("Demonstrations",PAGES,label_visibility="collapsed")
    st.divider()
    st.caption("All interactive experiments use isolated temporary data. The original project and saved benchmarks are not changed.")

def head(title, subtitle):
    st.title(title)
    st.caption(subtitle)

def table(rows):
    if not rows:
        st.info("No matching records.")
    else:
        st.dataframe(pd.DataFrame(rows),hide_index=True,use_container_width=True)

def metric_row(items):
    for col,(label,value) in zip(st.columns(len(items)),items):
        col.metric(label,value)

def run_action(key, fn):
    try:
        with st.spinner("Running the custom DBMS…"):
            st.session_state[key]=fn()
    except Exception as exc:
        st.session_state.pop(key,None)
        st.error(str(exc))

def bar(rows, x, ys):
    st.bar_chart(pd.DataFrame(rows).set_index(x)[ys],use_container_width=True)

@st.cache_resource(show_spinner=False)
def get_embedder(mode):
    if mode=="MiniLM (pretrained)":
        return live.PretrainedEmbedder()
    return live.FixtureEmbedder()

if page=="Overview":
    st.markdown("""
    <div class="hero"><div class="kicker">CSAI302 · ADVANCED DATABASE SYSTEMS</div>
    <h1>Retail Orders &amp; Product Search</h1>
    <p>Explore storage, SQL, transactions, distributed consistency and semantic retrieval in one custom database engine.</p></div>
    """,unsafe_allow_html=True)
    metric_row([("Core milestones","6"),("Bonus index","IVF"),("MiniLM dimension","384"),("Validation (Windows)","107 / 107")])
    st.caption("Validation count is the previously observed Windows test run, not a new test execution by this page.")
    st.subheader("Live demonstration")
    cards=[
        ("01—02", "Storage and indexing", "Compare physical layouts, buffer policies, B+ Tree and LSM."),
        ("03", "SQL processing", "Execute a transaction-visible SELECT and inspect its physical plan."),
        ("04", "Transactions & recovery", "Commit or abort orders, and recover from an interrupted transaction."),
        ("05", "Distributed coordination", "Route writes across shards, isolate a Raft leader, and test 2PC."),
        ("07", "Semantic search", "Search products with MiniLM, SQL filters, cosine scoring and custom IVF."),
        ("06", "Evidence & benchmarks", "Inspect measured timing, throughput and recall results."),
    ]
    for i in range(0,len(cards),2):
        for col,(number,title,description) in zip(st.columns(2),cards[i:i+2]):
            with col.container(border=True):
                st.caption(number)
                st.subheader(title)
                st.write(description)
    st.info("Select a demonstration from the left sidebar. The distributed engine is a single-process simulation, not a network deployment.")

elif page=="M1 · Storage":
    head("Storage engine","M1 / Compare row and columnar storage using the actual buffer pool.")
    with st.form("storage"):
        a,b,c=st.columns(3)
        n=a.slider("Rows per layout",100,3000,1000,100)
        policy=b.selectbox("Replacement policy",["LRU","FIFO"])
        cap=c.select_slider("Buffer capacity (pages)",options=[4,8,16,32,64],value=8)
        go=st.form_submit_button("Run storage experiment",type="primary")
    if go: run_action("storage_result",lambda:live.storage_demo(n,policy,cap))
    if "storage_result" in st.session_state:
        rows=st.session_state.storage_result
        st.subheader("Measured timings (ms)")
        bar(rows,"Layout",["Insert ms","Projection ms"])
        st.subheader("Physical I/O and cache counters")
        table(rows)
        st.caption("Projection is averaged over three scans. Cache counters include population and scans. Timings vary by machine and cache state.")

elif page=="M2 · Indexing":
    head("Access paths","M2 / Measure the same equality query using a scan, B+ Tree and LSM Tree.")
    with st.form("index"):
        a,b=st.columns(2)
        n=a.slider("Number of orders",300,3000,1500,100)
        customer=b.number_input("Customer ID",0,49,7)
        go=st.form_submit_button("Compare index strategies",type="primary")
    if go: run_action("index_result",lambda:live.index_demo(n,int(customer)))
    if "index_result" in st.session_state:
        rows,ids=st.session_state.index_result
        st.success("All access paths returned identical records.")
        metric_row([("Matches",rows[0]["Matches"]),("Scan (ms)",rows[0]["Query ms"]),("B+ Tree (ms)",rows[1]["Query ms"]),("LSM (ms)",rows[2]["Query ms"])])
        bar(rows,"Strategy",["Query ms"])
        table(rows)
        st.caption("Index build time is measured separately; the chosen access path is shown by the real optimizer.")
        st.write("Sample matching IDs:",ids)

elif page=="M3 · SQL engine":
    head("SQL workspace","M3 / Execute a SELECT against transaction-visible order and inventory pages.")
    examples={"Orders with inventory (JOIN)":live.JOIN_SQL,"Current inventory":"SELECT * FROM inventory ORDER BY product",
              "Orders":"SELECT * FROM orders ORDER BY id","Aggregate quantities":"SELECT product, sum(quantity) AS total FROM orders GROUP BY product"}
    selected=st.selectbox("Example query",list(examples))
    sql=st.text_area("SQL statement",examples[selected],height=140,key="query-"+selected)
    if st.button("Execute SQL",type="primary"): run_action("sql_result",lambda:live.query_demo(sql))
    if "sql_result" in st.session_state:
        result=st.session_state.sql_result
        p=result["plan"]
        metric_row([("Result rows",len(result["rows"])),("Execution (ms)",p["elapsed_ms"]),("Read pages",p["pages_read"]),("Access path",p["access_path"])])
        st.subheader("Result set")
        table(result["rows"])
        st.subheader("Actual physical plan")
        st.code(p["plan_text"],language=None)
    with st.expander("Available table schemas"):
        st.code("orders(id INT, product INT, quantity INT)\ninventory(product INT, stock INT)",language="sql")
        st.caption("Writes are demonstrated using the transaction API on the next page.")

elif page=="M4 · Transactions":
    head("Order processing & recovery","M4 + M6 / See the effect of commit, rollback and WAL crash recovery.")
    with st.form("transaction"):
        a,b=st.columns(2)
        qty=a.slider("New order quantity",1,8,2)
        action=b.radio("Transaction outcome",["Commit","Rollback","Crash before commit"])
        go=st.form_submit_button("Run transaction",type="primary")
    if go: run_action("tx_result",lambda:(action,*live.transaction_demo(qty,action)))
    if "tx_result" in st.session_state:
        action,before,staged,after=st.session_state.tx_result
        st.success("Verified: "+("both changes committed." if action=="Commit" else "no uncommitted changes remain."))
        metric_row([("Stock before",before["inventory"][0]["stock"]),("Staged stock",staged["inventory"][0]["stock"]),
                    ("Final stock",after["inventory"][0]["stock"]),("Committed orders",len(after["orders"]))])
        a,b,c=st.tabs(["Before transaction","Inside transaction","Final visible state"])
        for tab,data in zip((a,b,c),(before,staged,after)):
            with tab:
                st.write("Orders"); table(data["orders"])
                st.write("Inventory"); table(data["inventory"])

elif page=="M5 · Distributed":
    head("Distributed transactions","M5 + M6 / Three logical shards with three simulated Raft replicas each.")
    scenario=st.radio("Failure scenario",["Healthy commit","Isolate leader","Reject prepare","Lose quorum"],horizontal=True)
    if st.button("Execute cross-shard 2PC",type="primary"):run_action("dist_result",lambda:(scenario,live.distributed_demo(scenario)))
    if "dist_result" in st.session_state:
        scenario,r=st.session_state.dist_result
        (st.success if r["decision"]=="commit" else st.warning)("2PC decision: "+r["decision"].upper())
        metric_row([("Before — leader",r["old_leader"]),("After — leader",r["new_leader"]),("Decision time (ms)",f"{r['elapsed']:.3f}")])
        st.subheader("Replica state after scenario")
        for col,shard in zip(st.columns(3),["s0","s1","s2"]):
            with col.container(border=True):
                st.markdown("**Shard "+shard+"**")
                for n in r["after"]:
                    if n["Shard"]==shard:
                        role=n["Raft role"]
                        mark="🟢" if n["Quorum"] else "🔴"
                        st.write(mark+" "+n["Node"]+" · "+role)
                        st.caption("Term "+str(n["Term"])+" | reachable "+str(n["Reachable replicas"])+"/3")
        st.subheader("Routing and final committed values")
        table(r["routes"])
        if r["read_recovered"]:
            st.caption("Quorum was restored before reading the committed values.")
        with st.expander("Replica state before failure"):
            table(r["before"])
        with st.expander("Full replica state after scenario"):
            table(r["after"])
    st.caption("Network partitions are simulated inside one Python process; decision times do not represent production network latency.")

elif page=="M7 · Product search":
    head("Semantic product search","Bonus / SQL-filtered retrieval with the custom IVF index and optional real MiniLM.")
    with st.form("semantic"):
        query=st.text_input("Search query","wireless headphones")
        mode=st.selectbox("Embedding encoder",["MiniLM (pretrained)","Offline fixture (hashed words)"])
        a,b,c=st.columns(3)
        category=a.selectbox("Category",["All","Audio","Computers","Kitchen"])
        price=b.number_input("Maximum price",0.0,1000.0,120.0,5.0)
        k=c.slider("Top k",1,8,3)
        a,b=st.columns(2)
        nlist=a.slider("IVF clusters (nlist)",1,8,4)
        nprobe=b.slider("Probe lists (nprobe)",1,8,2)
        go=st.form_submit_button("Search products",type="primary")
    if go:
        run_action("search_result",lambda:live.semantic_demo(get_embedder(mode),query,category,price,k,nlist,min(nprobe,nlist)))
    if "search_result" in st.session_state:
        r=st.session_state.search_result
        if r["model"].startswith("fixture"):
            st.warning("Offline test fixture — not a pretrained semantic model.")
        else:
            st.success("Using real pretrained embeddings: "+r["model"])
        metric_row([("Dimensions",r["dimension"]),("Eligible products",r["eligible"]),
                    ("Recall@k","N/A" if r["recall"] is None else f"{r['recall']:.0%}"),
                    ("IVF total (ms)",f"{r['ivf_ms']:.2f}")])
        a,b=st.columns(2)
        with a:
            st.subheader("IVF results")
            for hit in r["ivf"]:
                with st.container(border=True):
                    st.markdown("**"+hit["Description"]+"**")
                    st.caption(f"#{hit['ID']} · {hit['Category']} · {hit['Price']:.2f}")
                    st.write(f"Cosine similarity: {hit['Cosine similarity']:.4f}")
                    st.progress(max(0.0,min(1.0,hit["Cosine similarity"])))
            if not r["ivf"]:st.info("No matching products.")
        with b:
            st.subheader("Exact search baseline")
            table(r["exact"])
            metric_row([("Exact total (ms)",f"{r['exact_ms']:.2f}"),("Catalog ingestion (ms)",f"{r['ingestion']:.2f}")])
        st.caption("Total times include query encoding, SQL filtering and, for IVF, index rebuild. Recall uses the exact result ID set as reference.")
    with st.expander("Sample product catalog"):
        table([dict(zip(["ID","Description","Category","Price"],row)) for row in live.CATALOG])

elif page=="Benchmarks":
    head("Performance evidence","M6 / Read the measured benchmark artifact from your own project folder.")
    try:
        d=live.read_benchmarks(ROOT)
        st.info("Saved embedding mode: "+d["embedding_model"]+" · "+str(d["embedding_dimension"])+" dimensions")
        m=d["machine"]
        st.caption(f"{m.get('os','')} | {m.get('cpu','')} | Python {m.get('python','')} | {m.get('measured_runs','?')} measured runs")
        a,b,c=st.tabs(["Storage + WAL","Distributed scaling","IVF comparison"])
        with a:
            rows=[{"Rows":int(n),"Commit ms":v["write_ms"]["mean"],"Query ms":v["query_ms"]["mean"],"Recovery ms":v["recovery_ms"]["mean"]} for n,v in d["integrated"].items()]
            st.line_chart(pd.DataFrame(rows).set_index("Rows"),use_container_width=True)
            table(rows)
        with b:
            rows=[{"Shards":int(n),"Transactions/s":v["transactions_per_s"]["mean"],"Failover ms":v["failover_ms"]["mean"]} for n,v in d["distributed"].items()]
            st.bar_chart(pd.DataFrame(rows).set_index("Shards")[["Transactions/s"]])
            table(rows)
        with c:
            rows=[{"Case":name,"Recall@k":v["recall_at_k"]["mean"],"Exact ms":v["exact_ms"]["mean"],
                   "IVF ms":v["ann_ms"]["mean"],"Build ms":v["build_ms"]["mean"],"Index bytes":v["index_json_bytes"]["mean"]}
                  for name,v in d["ann"].items()]
            bar(rows,"Case",["Exact ms","IVF ms"])
            table(rows)
            st.caption("Retrieval experiments use controlled synthetic vectors. Encoder and hybrid end-to-end metrics are measured separately.")
            if "hybrid" in d:
                metric_row([("Exact hybrid ms",round(d["hybrid"]["exact_e2e_ms"]["mean"],3)),("IVF hybrid ms",round(d["hybrid"]["ivf_e2e_ms"]["mean"],3))])
        st.download_button("Download raw measured results",(ROOT/"benchmarks/results/full_integration.json").read_bytes(),
                           file_name="full_integration.json",mime="application/json")
    except (FileNotFoundError,KeyError,ValueError) as exc:
        st.warning(f"Benchmark results unavailable: {exc}. Run benchmarks/bench_full_integration.py first.")
