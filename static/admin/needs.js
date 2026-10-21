// "Needs attention" on the Overview, as plain data (no DOM), so it can be tested on its own:
// one row per kind of problem. A kind with a single shop names it and opens that shop; a kind
// with several becomes one row with a count that opens the list filtered to them. Each row also
// carries its count, a tone for the count tile and the label of its one action button (dashboards
// v6). No imports, so tests/test_admin_needs.py can run it with Node.

export const VISIBLE = 5;   // rows shown before "Show all"

const PLAN = { commission: 'Commission', subscription: 'Subscription' };
const arr = v => (Array.isArray(v) ? v : []);
const enc = encodeURIComponent;
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;   // same as /dashboard/ui.js
const rupees = r => `₹${r}`;

// Tile tone and button label per kind: [tone, label for one, label for several]
const LOOK = {
  leads: ['new', 'Call back', 'Call back'],
  hours: ['warn', 'Set hours', 'Set hours'],
  logins: ['late', 'Add login', 'Add logins'],
  route: ['warn', 'Add account', 'Add accounts'],
  trials: ['warn', 'Review plan', 'Review plans'],
  subscriptions: ['late', 'Collect', 'Collect'],
  menus: ['warn', 'Fix menu', 'Fix menus'],
};
const look = (key, count) => ({ count, tone: LOOK[key][0], action: LOOK[key][count === 1 ? 1 : 2] });

/** [{key, href, title, meta}] in order of urgency. Failed refunds are a group of their own on the screen. */
export function needs(o, today = new Date().toISOString().slice(0, 10), money = rupees) {
  o = o || {};
  const rows = [];
  const add = (key, list, one, many) => {
    if (list.length === 1) rows.push({ key, ...look(key, 1), ...one(list[0]) });
    else if (list.length > 1) rows.push({ key, ...look(key, list.length), ...many(list) });
  };

  const leads = Number(o.new_leads) || 0;
  if (leads) rows.push({ key: 'leads', ...look('leads', leads), href: '#/leads', title: plural(leads, 'new shop lead'), meta: 'Shops asked to join from the website. Call them back.' });

  add('hours', arr(o.hours_not_set),
    s => ({ href: `#/shops?open=${enc(s.id)}`, title: `${s.name} has no opening hours`, meta: "Students can't order until hours are set." }),
    l => ({ href: '#/shops?filter=nohours', title: `${l.length} shops have no opening hours`, meta: `${names(l)}. Students can't order from them until hours are set.` }));

  add('logins', arr(o.shops_without_login),
    s => ({ href: `#/vendors?missing=1&shop=${enc(s.id)}`, title: `${s.name} has no vendor login`, meta: 'Nobody can accept its orders. Add a login.' }),
    l => ({ href: '#/vendors?missing=1', title: `${l.length} shops have no vendor login`, meta: `${names(l)}. Nobody can accept their orders until they have a login.` }));

  add('route', arr(o.route_without_account),
    s => ({ href: `#/shops?open=${enc(s.id)}`, title: `${s.name} has no Razorpay linked account`, meta: 'Its payments stay with the platform. Add the account id or pay the shop by hand.' }),
    l => ({ href: '#/shops', title: `${l.length} shops have no Razorpay linked account`, meta: `${names(l)}. Their payments stay with the platform until the account id is added.` }));

  add('trials', arr(o.trials_ending),
    s => {
      const ended = String(s.trial_ends_on) < today;
      return {
        href: `#/earnings?tab=plans&shop=${enc(s.id)}`, title: `${s.name}: trial ${ended ? 'ended' : 'ends'} ${s.trial_ends_on}`,
        meta: s.blocked ? `It can't switch by itself: ${s.blocked}. Set it under Earnings.` : `Moves to ${PLAN[s.next_plan] || s.next_plan} the day after. Tell the shop.`,
      };
    },
    l => {
      const blocked = l.filter(s => s.blocked).length;
      return {
        href: '#/earnings?tab=plans', title: `${l.length} trials end within 7 days`,
        meta: `${names(l)}.${blocked ? ` ${plural(blocked, 'shop')} can't switch by itself: set the next plan under Earnings.` : ' Tell the shops before they move to their next plan.'}`,
      };
    });

  add('subscriptions', arr(o.subscriptions_overdue),
    p => ({ href: `#/earnings?tab=subscriptions&shop=${enc(p.shop_id)}`, title: `${p.shop_name}: subscription overdue`, meta: `${money(Number(p.amount_paise) / 100)} was due ${p.due_on}. Send a payment link or mark it paid.` }),
    l => ({ href: '#/earnings?tab=subscriptions', title: `${l.length} subscriptions overdue`, meta: `${names(l.map(p => ({ name: p.shop_name })))}. Send payment links or mark them paid.` }));

  add('menus', arr(o.flagged_items),
    f => {
      const problems = arr(f.problems);
      return { href: `#/menus?shop=${enc(f.shop_id)}`, title: `${f.shop_name}: ${plural(problems.length, 'menu problem')}`, meta: problems.map(p => p.message).filter(Boolean).slice(0, 2).join(' ') };
    },
    l => ({ href: `#/menus?shop=${enc(l[0].shop_id)}`, title: `${l.length} shops have menu problems`, meta: `${names(l.map(f => ({ name: f.shop_name })))}. Open each menu to fix them.` }));

  return rows;
}

/** "A, B, C and 45 more": enough to recognise the shops without a wall of names. */
export function names(list, show = 3) {
  const all = list.map(s => s.name).filter(Boolean);
  if (all.length <= show) return all.length > 1 ? `${all.slice(0, -1).join(', ')} and ${all[all.length - 1]}` : all.join('');
  return `${all.slice(0, show).join(', ')} and ${all.length - show} more`;
}
