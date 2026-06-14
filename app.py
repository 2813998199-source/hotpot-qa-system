from flask import Flask, render_template, request, jsonify
from arango import ArangoClient

app = Flask(__name__)

def get_db():
    client = ArangoClient(hosts='http://localhost:8529')
    return client.db('multihop_qa', username='root', password='admin123')

@app.route('/')
def index():
    db = get_db()
    stats = {
        'questions': db.collection('questions').count(),
        'documents': db.collection('documents').count(),
        'supporting': db.collection('supporting').count()
    }
    aql = """
    FOR q IN questions
      SORT q._key
      LIMIT 20
      RETURN {
        id: q._key,
        question: q.question,
        answer: q.answer,
        type: q.type,
        level: q.level,
        supporting_count: LENGTH(q.supporting_titles)
      }
    """
    questions = [doc for doc in db.aql.execute(aql)]
    return render_template('index.html', stats=stats, questions=questions)

@app.route('/api/stats')
def api_stats():
    db = get_db()
    return jsonify({
        'questions': db.collection('questions').count(),
        'documents': db.collection('documents').count(),
        'supporting': db.collection('supporting').count()
    })

@app.route('/api/search')
def api_search():
    keyword = request.args.get('keyword', '')
    db = get_db()
    aql = """
    FOR q IN questions
      FILTER q.question LIKE @keyword OR q.answer LIKE @keyword
      LIMIT 50
      RETURN {
        id: q._key,
        question: q.question,
        answer: q.answer,
        type: q.type,
        level: q.level
      }
    """
    cursor = db.aql.execute(aql, bind_vars={'keyword': '%{}%'.format(keyword)})
    return jsonify([doc for doc in cursor])

@app.route('/api/query/<qid>')
def api_query(qid):
    db = get_db()
    q = db.collection('questions').get(qid)
    if not q:
        return jsonify({'error': 'not found'}), 404
    aql = """
    FOR v, e IN 1..1 OUTBOUND @start supporting
      RETURN {doc_id: v._key, title: v.title, sent_id: e.sent_id}
    """
    docs = [doc for doc in db.aql.execute(aql, bind_vars={'start': 'questions/{}'.format(qid)})]
    clusters = []
    if len(docs) > 1:
        keys = [d['doc_id'] for d in docs]
        aql2 = """
        FOR d IN documents
          FILTER d._key IN @keys
          FOR v, e IN 1..1 OUTBOUND d doc_similarity
            FILTER v._key IN @keys
            RETURN {from: d.title, to: v.title, shared: e.shared_keywords}
        """
        clusters = [c for c in db.aql.execute(aql2, bind_vars={'keys': keys})]
    return jsonify({
        'question': q['question'],
        'answer': q['answer'],
        'type': q['type'],
        'level': q['level'],
        'supporting_documents': docs,
        'clusters': clusters
    })

@app.route('/api/graph/<qid>')
def api_graph(qid):
    db = get_db()
    nodes = []
    edges = []
    q = db.collection('questions').get(qid)
    if not q:
        return jsonify({'nodes': [], 'edges': []})
    nodes.append({
        'id': 'q_{}'.format(qid),
        'label': q['question'][:30],
        'group': 'question',
        'title': q['question']
    })
    aql = """
    FOR v, e IN 1..1 OUTBOUND @start supporting
      RETURN {doc: v, edge: e}
    """
    for item in db.aql.execute(aql, bind_vars={'start': 'questions/{}'.format(qid)}):
        doc = item['doc']
        nodes.append({
            'id': 'd_{}'.format(doc['_key']),
            'label': doc['title'][:25],
            'group': 'document',
            'title': doc['title']
        })
        edges.append({
            'from': 'q_{}'.format(qid),
            'to': 'd_{}'.format(doc['_key']),
            'label': '支持-{}'.format(item['edge']['sent_id']),
            'arrows': 'to'
        })
        aql2 = """
        FOR v, e IN 1..1 OUTBOUND @doc doc_similarity
          LIMIT 5
          RETURN {to: v, edge: e}
        """
        for item2 in db.aql.execute(aql2, bind_vars={'doc': 'documents/{}'.format(doc['_key'])}):
            to_doc = item2['to']
            tid = 'd_{}'.format(to_doc['_key'])
            if not any(n['id'] == tid for n in nodes):
                nodes.append({
                    'id': tid,
                    'label': to_doc['title'][:25],
                    'group': 'related',
                    'title': to_doc['title']
                })
            edges.append({
                'from': 'd_{}'.format(doc['_key']),
                'to': tid,
                'label': ','.join(item2['edge']['shared_keywords'][:2]),
                'arrows': 'to',
                'color': '#ff9800'
            })
    return jsonify({'nodes': nodes, 'edges': edges})

@app.route('/api/cluster')
def api_cluster():
    db = get_db()
    aql = """
    FOR e IN doc_similarity
      COLLECT keyword = e.shared_keywords[0] INTO group
      LIMIT 20
      RETURN {
        keyword: keyword,
        count: LENGTH(group),
        docs: UNIQUE(FLATTEN(group[*].e._from, group[*].e._to))
      }
    """
    return jsonify([c for c in db.aql.execute(aql)])

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5003, debug=True)
