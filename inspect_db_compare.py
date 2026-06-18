from __future__ import annotations

import json
import sqlite3
from pathlib import Path


BASE = Path(r"C:\Users\Abner\Documents\VS Code\Dados Montador Integrado\banco-questoes")
TARGETS = [
    ("Informática", "DB_informatica.db"),
    ("Matemática", "DB_matematica.db"),
]


def inspect_db(materia: str, dbname: str):
    db = BASE / materia / dbname
    conn = sqlite3.connect(db)
    cur = conn.cursor()

    cur.execute("select count(*) from questions")
    total = cur.fetchone()[0]

    cur.execute(
        """
        select
            avg(length(ifnull(enunciado,''))),
            avg(length(ifnull(enunciado_html,''))),
            avg(length(ifnull(source_json,''))),
            avg(length(ifnull(imagens_json,''))),
            avg(length(ifnull(imagens_info_json,''))),
            avg(
                length(ifnull(alternativa_a_html,'')) +
                length(ifnull(alternativa_b_html,'')) +
                length(ifnull(alternativa_c_html,'')) +
                length(ifnull(alternativa_d_html,'')) +
                length(ifnull(alternativa_e_html,''))
            )
        from questions
        """
    )
    averages = cur.fetchone()

    cur.execute(
        """
        select
            max(length(ifnull(source_json,''))),
            max(length(ifnull(enunciado_html,''))),
            max(length(ifnull(imagens_info_json,''))),
            max(
                length(ifnull(alternativa_a_html,'')) +
                length(ifnull(alternativa_b_html,'')) +
                length(ifnull(alternativa_c_html,'')) +
                length(ifnull(alternativa_d_html,'')) +
                length(ifnull(alternativa_e_html,''))
            )
        from questions
        """
    )
    maximums = cur.fetchone()

    cur.execute("select modalidade, count(*) from questions group by modalidade order by modalidade")
    modalidades = cur.fetchall()

    cur.execute("select count(*) from questions where trim(ifnull(gabarito,'')) = ''")
    blank_gabarito = cur.fetchone()[0]

    cur.execute("select qid, assunto, length(ifnull(source_json,'')) as ls from questions order by ls desc limit 10")
    top_source = cur.fetchall()

    cur.execute(
        """
        select
            qid,
            assunto,
            length(ifnull(source_json,'')) as ls,
            length(ifnull(enunciado_html,'')) as leh,
            (
                length(ifnull(alternativa_a_html,'')) +
                length(ifnull(alternativa_b_html,'')) +
                length(ifnull(alternativa_c_html,'')) +
                length(ifnull(alternativa_d_html,'')) +
                length(ifnull(alternativa_e_html,''))
            ) as lah,
            updated_at
        from questions
        order by updated_at desc, qid
        limit 20
        """
    )
    latest_rows = cur.fetchall()

    cur.execute("select qid, assunto, source_json from questions")
    total_imgs = 0
    max_imgs = 0
    max_imgs_qid = ""
    bad_media_dirs = 0
    for qid, _assunto, source_json in cur.fetchall():
        try:
            data = json.loads(source_json or "{}")
        except Exception:
            continue
        imgs = list(data.get("Imagens") or [])
        total_imgs += len(imgs)
        if len(imgs) > max_imgs:
            max_imgs = len(imgs)
            max_imgs_qid = str(qid or "")
        media_dir = str(data.get("MediaDir") or "").strip()
        if media_dir and not Path(media_dir).exists():
            bad_media_dirs += 1

    conn.close()

    print(f"\n=== {materia} ===")
    print(
        {
            "total": total,
            "avg_enunciado": averages[0],
            "avg_enunciado_html": averages[1],
            "avg_source_json": averages[2],
            "avg_imagens_json": averages[3],
            "avg_imagens_info_json": averages[4],
            "avg_alt_html_total": averages[5],
            "max_source_json": maximums[0],
            "max_enunciado_html": maximums[1],
            "max_imagens_info_json": maximums[2],
            "max_alt_html_total": maximums[3],
            "modalidades": modalidades,
            "blank_gabarito": blank_gabarito,
            "total_imgs": total_imgs,
            "avg_imgs": (total_imgs / total) if total else 0,
            "max_imgs": max_imgs,
            "max_imgs_qid": max_imgs_qid,
            "bad_media_dirs": bad_media_dirs,
        }
    )
    print("top_source_json:")
    for row in top_source:
        print(row)
    print("latest_rows:")
    for row in latest_rows:
        print(row)


if __name__ == "__main__":
    for materia, dbname in TARGETS:
        inspect_db(materia, dbname)
