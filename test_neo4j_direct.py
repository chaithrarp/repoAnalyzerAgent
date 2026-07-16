import time
from dotenv import load_dotenv
import os
from neo4j import GraphDatabase

load_dotenv()
driver = GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]))

for i in range(5):
    try:
        with driver.session() as session:
            result = session.run("MATCH (n) RETURN count(n) AS c")
            print(f"attempt {i}: count = {result.single()['c']}")
    except Exception as e:
        print(f"attempt {i}: FAILED - {type(e).__name__}: {e}")
    time.sleep(2)

driver.close()