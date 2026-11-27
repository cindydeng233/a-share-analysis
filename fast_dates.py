"""Parse provider numeric dates without strptime's process-wide locale lock."""
from datetime import datetime
def minute_date(value):
 if len(value)!=12 or not value.isdigit():raise ValueError('Invalid minute stamp')
 return datetime(int(value[:4]),int(value[4:6]),int(value[6:8]),int(value[8:10]),int(value[10:12]))
