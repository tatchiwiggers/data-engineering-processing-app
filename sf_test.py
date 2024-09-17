import snowflake.connector

conn = snowflake.connector.connect(
    user='tatchiwiggers',
    password='***REMOVED***',
    account='https://eikqune-ha60087.snowflakecomputing.com'
)
print("Connected to Snowflake!")
conn.close()
