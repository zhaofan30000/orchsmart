import os

import couchdb


def delete_db(server, db_name):
    if db_name in server:
        server.delete(db_name)


def get_db(server, db_name):
    if db_name in server:
        db = server[db_name]
    else:
        db = server.create(db_name)
    return db


def get_connected_server(user, password, ip=None):
    if ip is None:
        url = os.environ.get("COUCH_DB_URL") or "http://localhost:5984/"
    else:
        url = f"http://{ip}:5984/"
    server = couchdb.Server(url)
    server.resource.credentials = (user, password)
    return server


def doc_replicate(server, src, target):
    server.replicate(src, target)

def get_first_doc(db):
    return db[next(iter(db))]


def get_doc(db, id):
    return db.get(id)


def set_doc(db, id, doc):
    db[id] = doc

def save_doc(db, doc):
    db.save(doc)


