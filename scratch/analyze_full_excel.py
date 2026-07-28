import os
import sys
import zipfile
import xml.etree.ElementTree as ET
import re
import random
import string
from collections import defaultdict

def parse_excel():
    with zipfile.ZipFile('Project2_merged_data.xlsx') as z:
        shared_strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            tree = ET.fromstring(z.read('xl/sharedStrings.xml'))
            for elem in tree.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'):
                shared_strings.append(elem.text or "")

        sheet_tree = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        rows = list(sheet_tree.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row'))

        data = []
        for r in rows[1:]:
            cols = []
            for c in r.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
                t = c.attrib.get('t')
                v = c.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v')
                val = v.text if v is not None else ""
                if t == 's' and val != "":
                    val = shared_strings[int(val)]
                cols.append(val.strip())
            
            if len(cols) >= 8 and any(cols):
                # Columns: Area, SubArea, Shop, Category, Item, Variant, Price, Notes
                area = cols[0]
                sub_area = cols[1]
                shop = cols[2]
                category = cols[3]
                item = cols[4]
                variant = cols[5] if len(cols) > 5 else ""
                price_str = cols[6] if len(cols) > 6 else "0"
                notes = cols[7] if len(cols) > 7 else ""

                try:
                    price = float(price_str) if price_str else 0.0
                except ValueError:
                    price = 0.0

                data.append({
                    "area": area,
                    "sub_area": sub_area,
                    "shop": shop,
                    "category": category,
                    "item": item,
                    "variant": variant,
                    "price": price,
                    "notes": notes
                })
        return data

def analyze():
    items = parse_excel()
    print(f"Total raw rows parsed: {len(items)}")

    areas = set()
    sub_areas = set()
    shops = set()
    categories = set()
    
    shop_cats = defaultdict(set)
    cat_item_counts = defaultdict(int)
    cat_distinct_item_counts = defaultdict(set)
    shop_area_map = {}
    
    anomalies = []

    for idx, d in enumerate(items, 1):
        if not d["area"] or not d["sub_area"] or not d["shop"] or not d["category"] or not d["item"]:
            anomalies.append(f"Row {idx} missing required fields: {d}")

        areas.add(d["area"])
        sub_areas.add((d["area"], d["sub_area"]))
        shops.add(d["shop"])
        categories.add((d["shop"], d["category"]))
        shop_cats[d["shop"]].add(d["category"])
        shop_area_map[d["shop"]] = (d["area"], d["sub_area"])
        
        cat_key = (d["shop"], d["category"])
        cat_item_counts[cat_key] += 1
        cat_distinct_item_counts[cat_key].add(d["item"].strip())

    print(f"Total Unique Areas: {len(areas)} -> {sorted(list(areas))}")
    print(f"Total Unique SubAreas: {len(sub_areas)}")
    print(f"Total Unique Shops: {len(shops)}")
    print(f"Total Unique Categories: {len(categories)}")

    # 1. Large Categories (> 20 distinct base items)
    print("\n==========================================================================")
    print(" 1. CATEGORIES EXCEEDING 20 DISTINCT BASE ITEMS (NEED 15-ITEM PAGINATION)")
    print("==========================================================================")
    large_cats = []
    for (sh, cat), dist_items in cat_distinct_item_counts.items():
        if len(dist_items) > 20:
            total_rows = cat_item_counts[(sh, cat)]
            large_cats.append((sh, cat, len(dist_items), total_rows))

    large_cats.sort(key=lambda x: x[2], reverse=True)
    for sh, cat, dist_cnt, tot_rows in large_cats:
        print(f"  * Shop: {sh:<25} | Category: {cat:<30} | Distinct Items: {dist_cnt:<3} (Total Rows: {tot_rows})")

    print(f"\nTotal Categories exceeding 20 items: {len(large_cats)}")

    # 2. Shops with BOTH Pizza Category AND Toppings Category
    print("\n==========================================================================")
    print(" 2. SHOPS QUALIFYING FOR AUTOMATED PIZZA + TOPPINGS ADD-ON FLOW")
    print("==========================================================================")
    qualifying_shops = []
    for sh, cat_set in shop_cats.items():
        has_pizza = any("pizza" in c.lower() for c in cat_set)
        has_topping = any("topping" in c.lower() for c in cat_set)
        if has_pizza and has_topping:
            pizza_cats = [c for c in cat_set if "pizza" in c.lower()]
            topping_cats = [c for c in cat_set if "topping" in c.lower()]
            qualifying_shops.append((sh, pizza_cats, topping_cats))

    for sh, p_cats, t_cats in qualifying_shops:
        print(f"  * Shop: {sh:<25} | Pizza Cats: {p_cats} | Topping Cats: {t_cats}")

    if not qualifying_shops:
        print("  None (No other shops in Excel have both a Pizza and a Topping category).")

    # 3. Anomaly Report
    print("\n==========================================================================")
    print(" 3. EXCEL DATA ANOMALIES / EDGE CASES AUDIT")
    print("==========================================================================")
    if anomalies:
        for a in anomalies:
            print(f"  * {a}")
    else:
        print("  Clean! No missing required fields or invalid rows found.")

    # 4. Generate Credentials for ALL ~42 Shops
    print("\n==========================================================================")
    print(" 4. COMPLETE CREDENTIALS TABLE FOR ALL SHOPS (~42 SHOPS)")
    print("==========================================================================")
    random.seed(42) # Deterministic for audit output
    creds = []
    for sh in sorted(list(shops)):
        username = re.sub(r'[^a-zA-Z0-9]', '', sh).lower()
        random_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
        password = f"{username}-{random_suffix}"
        area, sub_area = shop_area_map[sh]
        creds.append((sh, area, sub_area, username, password))
        print(f"  * Shop: {sh:<30} | Area: {area:<15} | Username: {username:<25} | Password: {password}")

if __name__ == "__main__":
    analyze()
