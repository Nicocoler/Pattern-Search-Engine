/** 只读列表需要完整数据才能做本地筛选。逐页读取，切换批次时终止旧请求。 */
export async function fetchPsePages<T>(url: string, params: URLSearchParams, signal?: AbortSignal): Promise<T[]> {
  const query = new URLSearchParams(params);
  query.set('limit', '200');
  const items: T[] = [];
  let total: number | undefined;
  do {
    query.set('offset', String(items.length));
    const res = await fetch(`${url}?${query}`, { signal });
    const json = await res.json();
    if (!res.ok || !json?.success || !Array.isArray(json.data?.items)) {
      throw new Error(json?.error?.message || `读取列表失败（HTTP ${res.status}）`);
    }
    const page = json.data as { items: T[]; total: number };
    total ??= page.total;
    if (page.total !== total || (page.items.length === 0 && items.length < total)) {
      throw new Error('列表已更新，请刷新后重试');
    }
    items.push(...page.items);
  } while (items.length < total);
  return items;
}
