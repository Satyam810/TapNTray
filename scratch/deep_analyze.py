import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter

def deep_analyze():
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
        
        print("Header:", header)
        
        areas = Counter()
        sub_areas_by_area = defaultdict(Counter)
        shops_by_subarea = defaultdict(Counter)
        categories_by_shop = defaultdict(Counter)
        variants = Counter()
        
        for r in data:
            if not r: continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""
            cat = r[3].strip() if len(r) > 3 else ""
            variant = r[5].strip() if len(r) > 5 else ""
            
            if area: areas[area] += 1
            if area and sub_area: sub_areas_by_area[area][sub_area] += 1
            if sub_area and shop: shops_by_subarea[(area, sub_area)][shop] += 1
            if shop and cat: categories_by_shop[shop][cat] += 1
            if variant: variants[variant] += 1

        print("\n--- AREAS BREAKDOWN ---")
        for area, count in areas.most_common():
            print(f"\nArea: {area} ({count} items)")
            for sa, sa_count in sub_areas_by_area[area].items():
                shops_list = list(shops_by_subarea[(area, sa)].keys())
                print(f"  Block/Sub-Area: {sa} ({sa_count} items) -> {len(shops_list)} shops: {shops_list}")
                
        print("\n--- SAMPLE VARIANTS ---")
        print("Top variants:", variants.most_common(10))

if __name__ == '__main__':
    deep_analyze()
