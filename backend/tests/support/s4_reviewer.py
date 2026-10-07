"""Published ordinary reviewer fixture for generic table authoring, never a model route."""
import json
import uuid


def seed_reviewer(conn, user_id):
    sid, vid = uuid.uuid4().hex, uuid.uuid4().hex
    conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
        applicable_review_type,execution_profile,skill_scope,status,owner_user_id,
        visibility_scope,created_at,updated_at)
        VALUES(%s,'单对象核对',%s,'general','general','general_flexible','general',
        'published',%s,'user','test','test')""", (sid, sid, user_id))
    conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
        runtime_mode,runtime_status,is_published,validation_result,input_schema_json,
        logic_notes,created_at)
        VALUES(%s,%s,'v1','default','ready',1,'pass',%s,'按用户口径核对：{{input}}','test')""",
        (vid, sid, json.dumps({'fields':[{'key':'input','type':'text','required':True}]})))
    return {'skill_id':sid,'skill_version_id':vid}
