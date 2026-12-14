/** 复制给 AI 的提示词；措辞与 README、upload.py 保持一致。 */
(function () {
  const SKILL_SOURCE = 'https://github.com/LyraG99/coze2bdpan-skill.git';

  function installStep(skill) {
    return [
      `1. 如果还没有安装 ${skill} 技能，先从 git 仓库安装，安装后删除临时目录：`,
      `   git clone --depth 1 ${SKILL_SOURCE} "<临时目录>"`,
      `   python3 "<临时目录>/skills/${skill}/scripts/install.py" install "<临时目录>/skills/${skill}" --targets claude`,
      '   Codex 用 --targets codex；Windows 用 py -3 代替 python3。',
    ].join('\n');
  }

  function migrationPrompt(workflowName, filename) {
    return [
      `请用 coze2bdpan 技能把我的扣子工作流「${workflowName}」迁移成 Skill，并上传到我的百度网盘。`,
      `中间 JSON 文件是 ${filename}（在我的浏览器下载目录，我会附上或告诉你路径）。`,
      '',
      installStep('coze2bdpan'),
      '2. 按 coze2bdpan 技能 SKILL.md 中「方式一：迁移扣子工作流」的步骤完成转换、验证和上传，需要我确认的事项逐一问我。',
      '3. 最后给我 install_url 和 install_prompt。',
    ].join('\n');
  }

  globalThis.cozePrompts = { installStep, migrationPrompt };
})();
