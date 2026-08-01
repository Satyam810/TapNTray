import zipfile
import xml.etree.ElementTree as ET

def check_excel_shops():
    excel_path = 'Project2_merged_data.xlsx'
    with zipfile.ZipFile(excel_path) as z:
        shared_strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            ss_xml = z.read('xl/sharedStrings.xml')
            ss_root = ET.fromstring(ss_xml)
            for si in ss_root.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si'):
                text = "".join([t.text for t in si.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t') if t.text])
                shared_strings.append(text)
        
        sheet_xml = z.read('xl/worksheets/sheet1.xml')
        sheet_root = ET.fromstring(sheet_xml)
        
        rows = []
        for row in sheet_root.findall('.//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'):
            r_cells = []
            for c in row.findall('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
                cell_type = c.attrib.get('t')
                v = c.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v')
                cell_value = v.text if v is not None else ""
                if cell_type == 's' and cell_value.isdigit():
                    cell_value = shared_strings[int(cell_value)]
                r_cells.append(cell_value)
            rows.append(r_cells)
            
        data = rows[1:] # Skip header
        
        target_shops = ["kitchen ette", "nescafe", "tripti"]
        shop_breakdowns = {}

        for idx, r in enumerate(data, start=2): # 1-indexed Excel row
            if not r or len(r) < 3: continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""

            s_lower = shop.lower()
            for t in target_shops:
                if t in s_lower:
                    if shop not in shop_breakdowns:
                        shop_breakdowns[shop] = {}
                    loc_key = (area, sub_area)
                    if loc_key not in shop_breakdowns[shop]:
                        shop_breakdowns[shop][loc_key] = {"count": 0, "first_excel_row": idx, "sample_items": []}
                    shop_breakdowns[shop][loc_key]["count"] += 1
                    if len(shop_breakdowns[shop][loc_key]["sample_items"]) < 3:
                        item_name = r[4].strip() if len(r) > 4 else ""
                        cat_name = r[3].strip() if len(r) > 3 else ""
                        shop_breakdowns[shop][loc_key]["sample_items"].append((cat_name, item_name))

        print("==========================================================================")
        print(" RAW EXCEL INSPECTION REPORT FOR SHOPS: Kitchen Ette, Nescafe, Tripti     ")
        print("==========================================================================")
        
        for sname, locs in sorted(shop_breakdowns.items()):
            print(f"\n--- Shop Name in Excel: '{sname}' ---")
            print(f"Total Physical Locations in Excel: {len(locs)}")
            for (area, subarea), info in locs.items():
                print(f"  * Location: Area='{area}' | Sub-Area='{subarea}'")
                print(f"    - First Row in Excel: Row #{info['first_excel_row']}")
                print(f"    - Total Menu Items in this location: {info['count']}")
                print(f"    - Sample Items: {info['sample_items']}")

if __name__ == "__main__":
    check_excel_shops()
