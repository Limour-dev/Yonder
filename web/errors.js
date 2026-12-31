// Present guild errors without leaking application state into the transport.
const errors = {unauthorized: '密钥与公会不匹配或已失效', invalid_invite: '邀请码无效、已使用或已撤回',
  invite_unavailable: '该邀请已使用或已撤回，请刷新邀请记录',
  invalid_name: '请使用可见字符，不能使用成员 ID 格式', name_taken: '昵称已被租用，请换一个或留空加入',
  lease_changed: '租约已变化，请刷新昵称租约', too_early: '尚未进入续约期，请核对租约',
  receipt_lost: '旧回执已不可核实，没有重新投递。请先与对方核对，不要直接重发。',
  unread_changed: '未读位置已变化，请重新查看未读消息', invalid_members: '请填写其他公会成员的完整 ID',
  invalid_tags: '每组填写不同的可打印标签，不含空格。不能同时包含和排除同一标签；全选须填写标签。',
  invalid_language: '请使用语言代码，如 en 或 zh-Hans。',
  invalid_recipient: '请填写本公会其他成员的完整 ID',
  ubi_limit: '超过当前可领金额，请刷新额度',
  restricted: '本会公共活动受限，请到「个人菜单 → 我的公共活动」查看或主动消除。',
  no_accusations: '对方目前没有受到指控。',
  already_eternal: '这份文字已经永恒，无需再付款。',
  insufficient_funds: '可用余额不足', state_changed: '状态已变化，请刷新并重新核对',
  forbidden: '无权执行这项操作，请核对签署人、确认范围和可见性。',
  invalid_text: '请核对文本长度，不能只含空白', idempotency_conflict: '请求与旧收据不符，请核对原始输入'};

export function explain(action, data, key, result, {sourceMissing}) {
  const {error, hint} = result;
  if ((action === 'uses' || data.original_id) && ['not_found', 'forbidden', 'invalid_fields'].includes(error))
    throw Error('无法使用这份原文。请重新核对作者、读取权限、正文中的引用和新的可见范围。');
  if (action === 'send' && data.object_ids && error === 'invalid_fields')
    throw Error('寄物只限非临时私信。请核对双方的临时信偏好、引用的信件和物品 ID 是否重复。');
  if (action === 'send' && data.object_ids && error === 'forbidden')
    throw Error('没有寄出。请核对这些物品是否都在你身上。');
  if (data.before && ['cursor_lost', 'invalid_cursor'].includes(error)) throw Error('翻页位置已失效，请从首页重新查询。');
  if (action === 'profile' && error === 'state_changed') throw Error('对方刚刚改写了自述，请重新打开档案。');
  if (error === 'invalid_paragraph') throw Error('请核对来源段号。按原文空行分段，从 1 起。');
  if (action === 'confirm-delivery' && error === 'state_changed')
    throw Error('交付、确认或期限已变化。请重新核对承诺和账本。');
  if (error === 'not_found') {
    if (['profile', 'article', 'article-relations'].includes(action)) return null;
    if (action.includes('draft') || data.draft_sources) throw Error('请核对手稿、存放空间、段号和当前权限。');
    if (action === 'answers') throw Error('这份问题或它所依赖的条件尚不可用。');
    if (/issue|promise|delivery|clause/.test(action)) throw Error('找不到引用的内容，请核对编号与可见范围。');
    if (action === 'message') throw Error('本会话中找不到原消息，请核对会话和消息编号。');
    if (['publish-article', 'article-access'].includes(action)) {
      if (data.article_id) sourceMissing(data.article_id);
      throw Error('文献不存在或已撤下，请重新搜索或检查引用 ID。');
    }
  }
  throw Error(errors[error] || (hint ? `${error}: ${hint}` : error));
}
