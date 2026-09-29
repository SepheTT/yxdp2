"""Explicit offline-development indexing command. No QA/model generation."""
import argparse
import json
from app.core.database import get_conn
from app.services.patient_record_sourceqa_index import build_index,load_user


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id',required=True)
    parser.add_argument('--version-id',action='append',required=True)
    args=parser.parse_args()
    for version in args.version_id:
        with get_conn() as conn:
            result=build_index(conn,version,load_user(conn,args.user_id))
            conn.commit()
        print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
