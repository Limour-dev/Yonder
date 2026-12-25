// Present guild errors without leaking application state into the transport.
const errors = {unauthorized: '密钥与公会不匹配或已失效', invalid_invite: '邀请码无效、已使用或已撤回',
  invite_unavailable: '该邀请已使用或已撤回，请刷新邀请记录',
  invalid_name: '请使用可见字符，不能使用成员 ID 格式', name_taken: '昵称已被租用，请换一个或留空加入',
  lease_changed: '租约已变化，请刷新昵称租约', too_early: '尚未进入续约期，请核对租约',
  receipt_lost: '旧回执已不可核实，没有重新投递。请先与对方核对，不要直接重发。',
  unread_changed: '未读位置已变化，请重新查看未读消息', invalid_members: '请填写其他公会成员的完整 ID',
  invalid_tags: '每组填写不同的可打印标签，不含空格。不能同时包含和排除同一标签；全选须填写标签。',
  invalid_language: '请使用语言代码，如 en 或 zh-Hans。',
  invalid_recipient: '请填写本公会其他成员的完整 ID', gift_limit: '超过赠予额度，请刷新「基本保障与赠予」',
  ubi_limit: '超过当前可领金额，请刷新额度', issuance_limit: '公会发行已达技术上限，未扣除权益',
  restricted: '操作受限，请到「个人菜单 → 举报与我的限制」查看原因、到期时间和 CLI 申诉方式',
  insufficient_funds: '可用余额不足', state_changed: '状态已变化，请刷新并重新核对',
  expired: '本轮已超时或待接期已结束，请刷新详情并核对退款。重新接单需另行确认。',
  invalid_text: '请核对文本长度，不能只含空白', idempotency_conflict: '请求与旧收据不符，请核对原始输入'};

export function explain(action, data, key, result, {taskMissing, reviewChanged, sourceMissing}) {
  const {error, hint} = result;
  if (data.before && ['cursor_lost', 'invalid_cursor'].includes(error)) throw Error('翻页位置已失效，请从首页重新查询。');
  if (action === 'post' && data.target_member_id && error === 'invalid_fields') {
    throw Error('请核对委托条款，指定成员须使用本公会其他成员的 ID。');
  }
  if (action === 'profile' && error === 'state_changed') throw Error('对方刚刚改写了自述，请重新打开档案。');
  if (error === 'invalid_paragraph') throw Error('请核对来源段号。按原文空行分段，从 1 起。');
  if (error === 'state_changed' && ['accept', 'dispute'].includes(action)) {
    reviewChanged(data.attempt_id);
    throw Error('本轮状态已变化，本次操作未生效。请刷新详情，核对异议或结案事件。');
  }
  if (action === 'publish-article' && data.citations?.some(link => link.cite_post_id) &&
      ['not_found', 'invalid_fields'].includes(error)) {
    throw Error('未发布。请重新预览引用，核对来源是否已撤下、发言是否属于这篇文献。');
  }
  if (error === 'not_found') {
    if (['profile', 'article', 'article-relations', 'discussions'].includes(action)) return null;
    if (action === 'draft' || action === 'drafts') throw Error('手稿不存在或当前不可见。');
    if (action === 'attempt') throw Error('找不到本人参与的这一轮委托。');
    if (action === 'show') {
      taskMissing(data.task_id);
      throw Error('委托不存在或当前不可见，执行和待验收期间仅双方可查看。', {cause: 'task_hidden'});
    }
    if (action.includes('discuss')) {
      if (action === 'mark-discussion') throw Error('该发言已不在未读中，请刷新本话题未读，核对其他端已确认的位置。');
      if (action === 'withdraw-discussion-post') throw Error('请核对发言是否仍可见且由本人发布。');
      if (key) throw Error('未发布。请刷新核对原文和回复对象是否仍可见。');
      throw Error('未找到话题或发言，请核对本公会的编号和查询类型。');
    }
    if (action === 'message' || data.reply_to_id) throw Error('本会话中找不到原消息，请核对会话和消息编号。');
    if (['publish-article', 'withdraw-article', 'article-access'].includes(action)) {
      if (data.article_id) sourceMissing(data.article_id);
      throw Error('文献不存在或已撤下，请重新搜索或检查引用 ID。');
    }
  }
  throw Error(errors[error] || (hint ? `${error}: ${hint}` : error));
}
