import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import test from 'node:test'
import { computed, ref } from 'vue'

const source = readFileSync(new URL('../src/views/HomeView.vue', import.meta.url), 'utf8')
  .split('<script setup>')[1].split('</script>')[0]
  .replace(/import[\s\S]*?from ['"][^'"]+['"]\s*/g, '')

async function setup(loggedIn, response) {
  let calls = 0
  const mounts = []
  const timers = []
  const fixture = { id: 'static', name: '示例', image: '/image.jpg', motifType: '龙纹' }
  const dependencies = {
    computed, ref,
    watch: (getter, callback) => callback(getter(), undefined),
    onMounted: callback => mounts.push(callback), onBeforeUnmount: () => {},
    useRouter: () => ({ push() {} }), patterns: [fixture], heroPanel: fixture,
    useLibraryStats: () => ({ stats: ref({}) }), OTHER_MOTIF: '其他',
    useMeta: () => ({ motifs: ref([]), dynasties: ref([]), carriers: ref([]), loadMeta() {} }),
    useAuth: () => ({ currentUser: ref(loggedIn ? { id: 1 } : null), isAuthenticated: ref(loggedIn) }),
    apiAsset: value => value,
    apiFetch: async () => { calls++; return response() },
    document: { hidden: false },
    window: {
      matchMedia: () => ({ matches: false }), clearInterval() {},
      setInterval: (callback, delay) => { timers.push({ callback, delay }); return timers.length },
    },
  }
  const state = new Function(...Object.keys(dependencies), source +
    '\nreturn { recommended, recommendationStatus, heroIndex };')(...Object.values(dependencies))
  mounts.forEach(callback => callback())
  await new Promise(resolve => setImmediate(resolve))
  return { state, timers, calls: () => calls }
}

test('guest keeps the 为你推荐 label and static cards without an API request', async () => {
  const result = await setup(false, () => { throw Error('unexpected') })
  assert.equal(result.calls(), 0)
  assert.equal(result.state.recommended.value[0].id, 'static')
  const template = readFileSync(new URL('../src/views/HomeView.vue', import.meta.url), 'utf8')
  assert.match(template, /class="hero__plate-kicker">为你推荐<\/p>/)
})

test('failed and empty responses preserve static cards', async () => {
  for (const response of [() => { throw Error('offline') }, () => ({ items: [] })]) {
    const result = await setup(true, response)
    assert.equal(result.state.recommended.value[0].id, 'static')
    assert.ok(result.state.recommendationStatus.value)
  }
})

test('five-second carousel changes cards without requesting new recommendations', async () => {
  const result = await setup(true, () => ({ items: [
    { id: 'first', image: '/a.jpg' }, { id: 'second', image: '/b.jpg' },
  ] }))
  const timer = result.timers.find(timer => timer.delay === 5000)
  assert.ok(timer)
  timer.callback()
  assert.equal(result.state.heroIndex.value, 1)
  timer.callback()
  assert.equal(result.state.heroIndex.value, 0)
  assert.equal(result.calls(), 1)
})
