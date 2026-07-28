import zipfile
import xml.etree.ElementTree as ET

wb_path = "Project2_merged_data.xlsx"
with zipfile.ZipFile(wb_path, 'r') as zip_ref:
    shared_strings_xml = zip_ref.read('xl/sharedStrings.xml')
    sheet1_xml = zip_ref.read('xl/worksheets/sheet1.xml')

root_ss = ET.fromstring(shared_strings_xml)
shared_strings = []
for si in root_ss.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si'):
    t = si.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')
    if t is not None and t.text:
        shared_strings.append(t.text)
    else:
        full_text = "".join([t_node.text for t_node in si.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t') if t_node.text])
        shared_strings.append(full_text)

root_sheet = ET.fromstring(sheet1_xml)
sheet_data = root_sheet.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheetData')

rows = []
for row in sheet_data.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
    row_data = []
    for c in row.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
        t = c.get('t')
        v = c.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v')
        val = v.text if v is not None else ""
        if t == 's' and val != "":
            val = shared_strings[int(val)]
        row_data.append(val)
    rows.append(row_data)

for r in rows[1:]:
    if len(r) >= 4 and r[2].strip() == "CHICAGO DELIGHTS":
        print(f"CHICAGO DELIGHTS Row: Category='{r[3]}', Item='{r[4]}', Variant='{r[5]}', Price='{r[6]}'")
