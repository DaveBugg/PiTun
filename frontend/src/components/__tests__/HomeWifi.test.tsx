import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { networkApi, recoveryApi, type HostInterface, type WifiSurvey } from '@/api/client'
import { ConfirmProvider } from '@/components/ConfirmModal'
import { HomeMode } from '@/components/HostRecoverySettings'
import WifiApSection from '@/components/WifiApSection'

afterEach(() => vi.restoreAllMocks())

function mount(element: React.ReactNode) {
  return render(<QueryClientProvider client={new QueryClient({defaultOptions:{ queries:{retry:false} }})}>
    <ConfirmProvider>{element}</ConfirmProvider>
  </QueryClientProvider>)
}

const home = { options: [{ ip: '10.7.0.1', cidr: '10.7.0.0/24' }], configured: false, selected: null }

it('displays the eligible LAN but offers no activation with a factory password', async () => {
  vi.spyOn(recoveryApi, 'home').mockResolvedValue(home)
  mount(<HomeMode locked />)
  expect(await screen.findByText(/10\.7\.0\.0/)).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
})

it('requires explicit owner confirmation for the selected LAN and clears the password', async () => {
  const enabled = {...home, configured: true, selected: '10.7.0.1'}
  vi.spyOn(recoveryApi, 'home').mockResolvedValueOnce(home).mockResolvedValue(enabled)
  const save = vi.spyOn(recoveryApi, 'setHome').mockResolvedValue(enabled)
  mount(<HomeMode locked={false} />)
  const pw = await screen.findByLabelText('Administrator password')
  const user = userEvent.setup()
  await user.type(pw, 'temporary')
  await user.click(screen.getByRole('button', { name: 'Enable home mode' }))
  expect(save).toHaveBeenCalledWith('10.7.0.1', 'temporary')
  expect(pw).toHaveValue('')
  expect(await screen.findByText('Require key')).toBeVisible()
})

const report: WifiSurvey = {
  radios: [{name:'radio1', phy:'phy1', driver:'test', concurrent:false, channels:{ '2.4':[1, 6], '5':[36] }}],
  dual:null, resources:{cpu:2, cores:4, free:1700, total:2048},
  measurements:[{name:'radio1', clients:2, channel:6, width:20, ap:true, scan:'off', bands:[
    {band:'2.4', basis:'busy', recommended:1, rows:[{channel:1,busy:15,count:0},{channel:6,busy:95,count:0}]},
    {band:'5',basis:null,recommended:null,rows:[{channel:36,busy:null,count:0}]},
  ]}],
}

function setup(dual = false) {
  const items = [{name:'eth1',wireless:false},{name:'radio1',wireless:true,ap_capable:true}] as HostInterface[]
  vi.spyOn(networkApi,'interfaces').mockResolvedValue({items, count:2, router_capable:true})
  const probe = vi.spyOn(networkApi,'wifiSurvey').mockResolvedValueOnce({
    radios: report.radios, dual:dual ? ['radio1','radio1'] : null,
  }).mockResolvedValue(report)
  const change = vi.fn()
  mount(<WifiApSection lan="eth1" extras="radio1" wan="eth0" wifi={{ enabled:true, ssid:'Test', passphrase:'',
    country:'DE', band:dual ? 'dual' : '2.4', channel:'6', channel5:'36', security:'wpa2', hidden:false }} onChange={change} />)
  return {probe, change, user:userEvent.setup()}
}

it('finds the secondary radio, analyzes only on demand and stages the recommendation', async () => {
  const {probe, change, user} = setup()
  expect(await screen.findByText(/driver does not advertise/)).toBeVisible()
  expect(probe).toHaveBeenCalledTimes(1)
  expect(probe).toHaveBeenCalledWith(['radio1'], 'eth0')
  await user.click(screen.getByText('Analyze Wi-Fi'))
  expect(await screen.findByText('95%')).toBeVisible()
  expect(probe).toHaveBeenLastCalledWith(['radio1'], 'eth0', true, false)
  expect(change).not.toHaveBeenCalled()
  await user.click(screen.getByText('Choose channel 1'))
  expect(change).toHaveBeenCalledWith('wifi_channel', 1)
  await user.click(screen.getByRole('button', {name:'5 GHz'}))
  expect(screen.getByText(/no reliable utilization/)).toBeVisible()
  expect(screen.queryByText('0%')).toBeNull()
})

it('shows both channel selectors on compatible hardware and asks before scanning', async () => {
  const {probe, user} = setup(true)
  expect(await screen.findByText('2.4 + 5 GHz available')).toBeVisible()
  expect(screen.getByText('Channel 2.4 GHz')).toBeVisible()
  expect(screen.getByText('Channel 5 GHz')).toBeVisible()
  await user.click(screen.getByText('Scan nearby networks'))
  expect(probe).toHaveBeenCalledTimes(1)
  await user.click(await screen.findByRole('button',{name:'Scan'}))
  await waitFor(() => expect(probe).toHaveBeenLastCalledWith(['radio1'],'eth0', true, true))
})
