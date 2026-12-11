import { expect, test } from '@playwright/test'
import { randomBytes } from 'node:crypto'

async function registerAndLogin(page: import('@playwright/test').Page) {
  const username = `e2e_${Date.now()}_${randomBytes(3).toString('hex')}`
  const phone = `1${String(Date.now() + randomBytes(2).readUInt16BE(0)).slice(-10)}`
  const password = `E2e-${randomBytes(12).toString('base64url')}`

  await page.goto('/register')
  // 品牌重构后认证页主标题为 EduAgent，副标题区分注册/登录。
  await expect(page.getByRole('heading', { name: 'EduAgent' })).toBeVisible()
  await expect(page.getByText('创建你的学习账户')).toBeVisible()
  await page.getByPlaceholder('请输入用户名').fill(username)
  await page.getByPlaceholder('请输入邮箱').fill(`${username}@example.com`)
  await page.getByPlaceholder('请输入手机号').fill(phone)
  await page.getByPlaceholder('请输入密码').fill(password)
  await page.getByPlaceholder('请再次输入密码').fill(password)
  await page.getByRole('button', { name: /^注册$/ }).click()
  await page.waitForURL('**/login', { timeout: 15_000 })

  await page.getByPlaceholder(/请输入用户名|用户名|账号/).fill(username)
  await page.getByPlaceholder(/请输入密码/).fill(password)
  await page.getByRole('button', { name: /登录/i }).click()
  await page.waitForURL(/\/(?!login)/, { timeout: 15_000 })
  await expect(page).not.toHaveURL(/login/)
}

/**
 * 最小 E2E 冒烟：用户端注册 → 登录 → “我的课程”页面可达。
 * 仅作为浏览器可用性冒烟，不替代 vitest 或正式 Provider 验收。
 */
test('user can register, login and render my courses', async ({ page }) => {
  await registerAndLogin(page)

  await page.goto('/my-courses')
  await expect(page.getByRole('heading', { name: '我的课程' })).toBeVisible()
  await expect(page).not.toHaveURL(/login/)
})

test('user can generate a personal course and start learning offline', async ({ page }) => {
  test.setTimeout(120_000)
  await registerAndLogin(page)

  await page.goto('/generation/0')
  await page.getByTestId('generation-goal-input').fill(
    '我想学习RAG应用开发，希望能做一个自己的知识库问答系统',
  )
  await page.getByRole('button', { name: '开始生成课程' }).click()

  // D1：任务创建成功后直达多智能体协作页（不再停留在旧工作台路由）。
  await page.waitForURL(/\/generation\/[1-9]\d*\/collaboration$/, { timeout: 20_000 })
  await expect(page.getByTestId('collaboration-layout')).toBeVisible({ timeout: 30_000 })
})
