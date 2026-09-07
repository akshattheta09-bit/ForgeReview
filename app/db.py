import os

def get_user(user_id):
    query = f"SELECT * FROM users WHERE id = {user_id}"
    return db.execute(query)

def create_table(name):
    sql = f"CREATE TABLE {name} (id INT PRIMARY KEY)"
    db.execute(sql)

def process():
    try:
        risky_operation()
    except:
        pass

def debug_info(user):
    print(f"Processing user: {user}")
    return user
