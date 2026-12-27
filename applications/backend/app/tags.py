from unicodedata import category, normalize

from fastapi import HTTPException


def clean_tags(names):
    if names is None:
        return None
    tags = [normalize("NFC", value.strip()) for value in names]
    if (len({value.casefold() for value in tags}) != len(tags)
            or any(not value or len(value)>64 or "," in value or any(category(c).startswith("C") for c in value)
                   for value in tags)):
        raise HTTPException(422, "Invalid or duplicate tag")
    return sorted(tags)


def replace_tags(cur, uid, entry_id, names):
    if names is None:
        return
    cur.execute("DELETE FROM transaction_tags WHERE user_id=%s AND transaction_id=%s", (uid,entry_id))
    if not names:
        return
    cur.execute("""INSERT INTO tags(user_id,name)
                   SELECT %s,n FROM unnest(%s::text[]) n ORDER BY n
                   ON CONFLICT (user_id,name) DO NOTHING""", (uid,names))
    cur.execute("""INSERT INTO transaction_tags(user_id,transaction_id,tag_id)
                   SELECT user_id,%s,id FROM tags WHERE user_id=%s AND name=ANY(%s::text[])""",
                (entry_id,uid,names))
