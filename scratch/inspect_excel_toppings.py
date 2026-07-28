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

header = rows[0]
print("Header:", header)

# Find rows matching 'topping' case-insensitively across all columns
topping_rows = []
for r in rows[1:]:
    r_str = " | ".join(r).lower()
    if "topping" in r_str or "extra" in r_str:
        topping_rows.append(r)

print(f"\nTotal rows with 'topping' or 'extra' in Excel: {len(topping_rows)}")
print("\nSample matching rows:")
for r in topping_rows[:25]:
    print("  *", r)
