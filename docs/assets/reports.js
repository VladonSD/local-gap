const find = selector => document.querySelector(selector)
const calculator = find('.calc')
if (calculator) {
  function calculate () {
    const tokens = Number(find('input[type=range]').value)
    find('#length').textContent = tokens + ' tokens'
    find('h1').textContent = 'How long to write ' + tokens + ' tokens?'
    for (const id of ['#local', '#cloud']) {
      const select = find(id)
      const caption = select.parentElement.querySelector('small') || document.createElement('small')
      caption.textContent = select.selectedOptions[0].textContent
      select.after(caption)
    }
    const times = ['#local', '#cloud'].map(id => tokens / Number(find(id).value))
    find('#times').replaceChildren(...times.map((seconds, i) => {
      const row = document.createElement('div')
      row.className = 'metric'
      const label = document.createElement('span')
      label.textContent = i ? 'Hosted' : 'Local'
      const value = document.createElement('strong')
      value.textContent = seconds.toFixed(2) + ' s'
      const bar = document.createElement('span')
      bar.className = 'rail'
      const fill = document.createElement('i')
      fill.style.width = (100 * seconds / Math.max(...times)) + '%'
      bar.append(fill)
      row.append(label, value, bar)
      return row
    }))
  }
  calculator.addEventListener('input', calculate)
  calculate()
}
if (find('.filters')) {
  const items = [...document.querySelectorAll('.library li')]
  function filter () {
    const q = find('input[type=search]').value.toLowerCase().trim().split(/\s+/)
    const topic = find('#topic').value
    const source = find('#source').value
    let n = 0
    for (const item of items) {
      const text = item.textContent.toLowerCase()
      item.hidden = !q.every(word => text.includes(word)) ||
        Boolean(topic && !item.dataset.topics.split('|').includes(topic)) ||
        Boolean(source && item.dataset.source !== source)
      if (!item.hidden) n++
    }
    find('#count').textContent = n ? n + ' of ' + items.length + ' videos' : 'No matches. Try fewer words or clear a filter.'
  }
  find('.filters').addEventListener('input', filter)
  filter()
}
function reveal () {
  const panel = document.getElementById(location.hash.slice(1))
  if (panel && panel.tagName === 'DETAILS') panel.open = true
}
document.querySelectorAll('a.metric').forEach(link => {
  link.addEventListener('click', () => { document.querySelector(link.hash).open = true })
})
window.addEventListener('hashchange', reveal)
reveal()
