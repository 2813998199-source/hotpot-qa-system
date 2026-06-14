import pandas as pd
import hashlib
import re
from collections import Counter
from arango import ArangoClient

def doc_key(title):
    return hashlib.md5(title.encode('utf-8')).hexdigest()[:16]

# 连接 ArangoDB
client = ArangoClient(hosts='http://localhost:8529')
sys_db = client.db('_system', username='root', password='admin123')

if not sys_db.has_database('multihop_qa'):
    sys_db.create_database('multihop_qa')

db = client.db('multihop_qa', username='root', password='admin123')

# 创建集合
for c in ['questions', 'documents']:
    if not db.has_collection(c):
        db.create_collection(c)

if not db.has_collection('supporting'):
    db.create_collection('supporting', edge=True)

if not db.has_collection('doc_similarity'):
    db.create_collection('doc_similarity', edge=True)

# 创建图
if not db.has_graph('qa_graph'):
    graph = db.create_graph('qa_graph')
    graph.create_edge_definition(
        edge_collection='supporting',
        from_vertex_collections=['questions'],
        to_vertex_collections=['documents']
    )
    graph.create_edge_definition(
        edge_collection='doc_similarity',
        from_vertex_collections=['documents'],
        to_vertex_collections=['documents']
    )

q_col = db.collection('questions')
d_col = db.collection('documents')
s_col = db.collection('supporting')
sim_col = db.collection('doc_similarity')

# 读取数据
print("读取 dev.parquet...")
df = pd.read_parquet('data/dev.parquet')
print("共 {} 条问题".format(len(df)))

# 1. 收集所有唯一文档（去重）
doc_map = {}
for idx, row in df.iterrows():
    ctx = row.get('context', {})
    titles = ctx.get('title', [])
    sentences = ctx.get('sentences', [])
    
    if hasattr(titles, 'tolist'):
        titles = titles.tolist()
    if hasattr(sentences, 'tolist'):
        sentences = sentences.tolist()
    
    for i, title in enumerate(titles):
        if title not in doc_map:
            sents = sentences[i] if i < len(sentences) else []
            if hasattr(sents, 'tolist'):
                sents = sents.tolist()
            doc_map[title] = {'sentences': sents, 'questions': []}
        doc_map[title]['questions'].append(str(row['id']))

print("发现 {} 篇唯一文档".format(len(doc_map)))

# 2. 插入文档
batch = []
for title, info in doc_map.items():
    batch.append({
        '_key': doc_key(title),
        'title': title,
        'sentences': info['sentences'],
        'question_ids': list(set(info['questions']))
    })
    if len(batch) >= 500:
        d_col.insert_many(batch, overwrite=True)
        batch = []
        print("已插入 {} 篇文档".format(d_col.count()))
if batch:
    d_col.insert_many(batch, overwrite=True)

# 3. 插入问题 + 支持事实边
for idx, row in df.iterrows():
    qid = str(row['id'])
    
    sf = row.get('supporting_facts', {})
    if hasattr(sf, 'to_dict'):
        sf = sf.to_dict()
    
    sf_titles = sf.get('title', [])
    sf_sent_ids = sf.get('sent_id', [])
    
    if hasattr(sf_titles, 'tolist'):
        sf_titles = sf_titles.tolist()
    if hasattr(sf_sent_ids, 'tolist'):
        sf_sent_ids = sf_sent_ids.tolist()
    
    # 插入问题
    q_col.insert({
        '_key': qid,
        'question': row['question'],
        'answer': str(row.get('answer', '')),
        'type': str(row.get('type', '')),
        'level': str(row.get('level', '')),
        'supporting_titles': sf_titles
    }, overwrite=True)
    
    # 插入支持事实边（问题 -> 文档）
    for i, title in enumerate(sf_titles):
        sid = sf_sent_ids[i] if i < len(sf_sent_ids) else -1
        s_col.insert({
            '_from': 'questions/{}'.format(qid),
            '_to': 'documents/{}'.format(doc_key(title)),
            'sent_id': int(sid)
        }, overwrite=True)

print("问题数: {}, 文档数: {}, 支持事实边: {}".format(
    q_col.count(), d_col.count(), s_col.count()))

# 4. 构建文档聚类边（共享关键词 >= 2）
print("构建文档聚类边...")
def get_keywords(title):
    words = re.findall(r'[A-Za-z][a-zA-Z]+', title.lower())
    return set(w for w in words if len(w) > 3)

doc_keys = list(doc_map.keys())
doc_keywords = {k: get_keywords(k) for k in doc_keys}

edge_count = 0
for i in range(len(doc_keys)):
    for j in range(i+1, len(doc_keys)):
        shared = doc_keywords[doc_keys[i]] & doc_keywords[doc_keys[j]]
        if len(shared) >= 2:
            sim_col.insert({
                '_from': 'documents/{}'.format(doc_key(doc_keys[i])),
                '_to': 'documents/{}'.format(doc_key(doc_keys[j])),
                'shared_keywords': list(shared),
                'weight': len(shared)
            }, overwrite=True)
            edge_count += 1
            if edge_count % 1000 == 0:
                print("已插入 {} 条聚类边".format(edge_count))

print("聚类边数: {}".format(edge_count))
print("导入完成!")
