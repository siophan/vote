"""Small OOXML workbook, inline text only for user data (never formulas)."""
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import re
from xml.sax.saxutils import escape

from app.rules import CHINA_TZ

NS = "http://schemas.openxmlformats.org/"
MAIN = NS + "spreadsheetml/2006/main"
REL = NS + "officeDocument/2006/relationships"
# Everything XML 1.0 forbids (controls, lone surrogates, U+FFFE/U+FFFF): one
# such character makes Excel reject the whole workbook.
NOT_XML = re.compile(r"[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def spreadsheet(records, view):
    title = "分润明细" if view == "finance" else "作品明细"
    data = BytesIO()
    with ZipFile(data,"w",ZIP_DEFLATED) as wb:
        wb.writestr("[Content_Types].xml",f'''<Types xmlns="{NS}package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
            <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>''')
        for path,kind,target in [("_rels/.rels","officeDocument","xl/workbook.xml"),
                                 ("xl/_rels/workbook.xml.rels","worksheet","worksheets/sheet1.xml")]:
            wb.writestr(path,f'<Relationships xmlns="{NS}package/2006/relationships"><Relationship Id="r1" Type="{REL}/{kind}" Target="{target}"/></Relationships>')
        wb.writestr("xl/workbook.xml",f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets><sheet name="{title}" sheetId="1" r:id="r1"/></sheets></workbook>')
        with wb.open("xl/worksheets/sheet1.xml","w") as sheet:
            def send(text):
                sheet.write(text.encode("utf8"))

            def row(values):
                send("<row>")
                for v in values:
                    if type(v) in (int, Decimal):
                        send(f"<c><v>{v}</v></c>")
                    else:
                        val = escape(NOT_XML.sub("", str(v or "")))
                        send(f'<c t="inlineStr"><is><t xml:space="preserve">{val}</t></is></c>')
                send("</row>")

            send(f'<worksheet xmlns="{MAIN}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews><cols><col min="1" max="22" width="23" customWidth="1"/></cols><sheetData>')
            if view == "finance":
                for values in records:
                    row(values)
            else:
                row(["排名" if view=="ranking" else "序号","作品编号","标题","赛期","赛事","组别","作者","城市",
                     "投稿时间（北京时间）","方式","视频号昵称","审核","展示","有效赞","分享访问","互动奖励（朵）","分类","异常",
                     "奖项","奖品","公示时间","发放时间"])
                def stamp(value):
                    return value.astimezone(CHINA_TZ).strftime("%Y-%m-%d %H:%M") if value else ""
                for n,s in enumerate(records,1):
                    p=s["award"] or {}
                    row([n,s["id"],s["title"],s["season"],s["event_title"],s["entry_group"],s["nickname"],s["city"],
                         stamp(s["created_at"]), "平台代找" if s["submit_mode"]=="platform_find" else "链接",s["finder_nickname"],
                         {"pending":"待审核","approved":"已通过","rejected":"已驳回"}.get(s["status"]),
                         "回收站" if s["recycled"] else "已展示" if s["online"] else "未展示",
                         s["likes"],s["visits"],s["interaction"],s["tag"],
                         " ".join(k for k,v in (("风控",s["risk"]),("播放异常",s["broken"]),("测试标记",s["test"])) if v),
                         p.get("name"),p.get("prize"),stamp(p.get("published_at")),stamp(p.get("issued_at"))])
            send("</sheetData></worksheet>")
    return data.getvalue()
