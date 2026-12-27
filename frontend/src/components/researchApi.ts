export async function research<T>(
  api: string,
  path: string,
  body?: object,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(api + '/api/pse/v1/research' + path, {
    signal,
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  const result = await response.json();
  if (!response.ok || !result.success) throw Error(result.error?.message || '请检查查询条件和参数范围');
  return result.data;
}
