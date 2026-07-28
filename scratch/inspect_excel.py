import zipfile
import xml.etree.ElementTree as ET

def inspect_excel():
    with zipfile.ZipFile('Project2_merged_data.xlsx') as z:
        shared_strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            ss_xml = z.read('xl/sharedStrings.xml')
            ss_root = ET.fromstring(ss_xml)
            for si in ss_root.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si'):
                text = "".join([t.text for t in si.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t') if t.text])
                shared_strings.append(text)
        
        wb_xml = z.read('xl/workbook.xml')
        wb_root = ET.fromstring(wb_xml)
        sheets = wb_root.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheets/{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheet')
        
        for idx, s in enumerate(sheets, start=1):
            sheet_name = s.attrib['name']
            sheet_filename = f"xl/worksheets/sheet{idx}.xml"
            
            print(f"=== Sheet: {sheet_name} ({sheet_filename}) ===")
            if sheet_filename not in z.namelist():
                print("Sheet file not found")
                continue
            
            sheet_xml = z.read(sheet_filename)
            sheet_root = ET.fromstring(sheet_xml)
            
            rows_data = []
            for row in sheet_root.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
                row_cells = []
                for c in row.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
                    cell_type = c.attrib.get('t')
                    v = c.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v')
                    cell_value = v.text if v is not None else ""
                    if cell_type == 's' and cell_value.isdigit():
                        cell_value = shared_strings[int(cell_value)]
                    row_cells.append(cell_value)
                rows_data.append(row_cells)
            
            print(f"Total Rows: {len(rows_data)}")
            for i, r in enumerate(rows_data[:20]):
                print(f"Row {i+1}: {r}")

if __name__ == '__main__':
    inspect_excel()
