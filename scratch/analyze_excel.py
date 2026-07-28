import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict

def analyze():
    with zipfile.ZipFile('Project2_merged_data.xlsx') as z:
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
            
        header = rows[0]
        data = rows[1:]
        
        areas = set()
        sub_areas = defaultdict(set)
        shops = defaultdict(set)
        categories = defaultdict(set)
        items_count = 0
        
        for r in data:
            if not r or len(r) == 0: continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""
            category = r[3].strip() if len(r) > 3 else ""
            item = r[4].strip() if len(r) > 4 else ""
            
            if area:
                areas.add(area)
            if area and sub_area:
                sub_areas[area].add(sub_area)
            if sub_area and shop:
                shops[(area, sub_area)].add(shop)
            if shop and category:
                categories[shop].add(category)
            if item:
                items_count += 1
                
        print("=== UNIQUE AREAS IN EXCEL ===")
        for a in sorted(areas):
            print(f"Area: '{a}'")
            for sa in sorted(sub_areas[a]):
                sh_list = sorted(shops[(a, sa)])
                print(f"   -- Sub Area / Block: '{sa}' -> {len(sh_list)} Shops: {sh_list[:5]}{'...' if len(sh_list) > 5 else ''}")
        print(f"\nTotal menu items found: {items_count}")

if __name__ == '__main__':
    analyze()
