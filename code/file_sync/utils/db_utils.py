import os

import couchdb


def get_connected_server():
    url = os.environ.get("COUCH_DB_URL", "http://localhost:5984/")
    server = couchdb.Server(url)
    server.resource.credentials = (os.environ["COUCH_DB_USER"], os.environ["COUCH_DB_PASS"])
    return server


def get_db(server, db_name):
    if db_name in server:
        return server[db_name]
    return server.create(db_name)
