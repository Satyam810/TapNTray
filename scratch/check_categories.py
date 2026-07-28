import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter

def analyze_all_shops():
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
            
        data = rows[1:]
        
        shops_by_area = defaultdict(lambda: defaultdict(set))
        cat_item_counts = Counter()
        
        for r in data:
            if not r: continue
            area = r[0].strip() if len(r) > 0 else ""
            sub_area = r[1].strip() if len(r) > 1 else ""
            shop = r[2].strip() if len(r) > 2 else ""
            cat = r[3].strip() if len(r) > 3 else ""
            item = r[4].strip() if len(r) > 4 else ""
            
            if area == "CC" or (area == "" and sub_area == "Amul IceCream Parlour"):
                area = "Uni-Hospital"
                sub_area = "CC"
                if not shop: shop = "Amul IceCream Parlour"
                
            if area and shop:
                shops_by_area[area][sub_area].add(shop)
            if area and shop and cat and item:
                cat_item_counts[(area, sub_area, shop, cat)] += 1

        print("=== 1 SHOP SELECTED PER AREA FOR SEEDING ===")
        areas = ["CSE Block", "UniMall", "Uni-Hospital", "Food Square", "Boys Hostel", "Girls Hostel"]
        for a in areas:
            print(f"\n--- Area: {a} ---")
            for sa in sorted(shops_by_area[a].keys()):
                shops = sorted(list(shops_by_area[a][sa]))
                print(f"  SubArea: {sa} -> Shops: {shops}")

        print("\n=== CATEGORIES WITH MORE THAN 15 ITEMS (DATA SIZE CHECK) ===")
        over_15 = []
        for (area, sa, shop, cat), cnt in cat_item_counts.most_common():
            if cnt > 15:
                over_15.append((area, sa, shop, cat, cnt))
                print(f"Area: {area:<15} | SubArea: {sa:<10} | Shop: {shop:<22} | Category: {cat:<25} | Items: {cnt}")
        print(f"\nTotal categories exceeding 15 items: {len(over_15)}")

if __name__ == '__main__':
    analyze_all_shops()
