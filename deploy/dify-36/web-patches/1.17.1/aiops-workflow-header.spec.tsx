import { render, screen } from '@testing-library/react'
import WorkflowHeader from '@/app/components/workflow-app/components/workflow-header'

const managed = vi.hoisted(() => ({ value: true }))
vi.mock('@/app/components/app/store', () => ({
  useStore: (selector: (s: unknown) => unknown) =>
    selector({
      appDetail: { id: 'app-c' },
      setCurrentLogItem: () => {},
      setShowMessageLogModal: () => {},
    }),
}))
vi.mock('@/service/aiops-management', () => ({
  useManagedApp: () => ({ status: { managed: managed.value } }),
}))
vi.mock('@/service/use-workflow', () => ({ useResetWorkflowVersionHistory: () => () => {} }))
vi.mock('@/app/components/workflow-app/hooks/use-is-chat-mode', () => ({
  useIsChatMode: () => true,
}))
vi.mock('@/app/components/workflow-app/components/workflow-header/chat-variable-trigger', () => ({
  default: () => null,
}))
vi.mock('@/app/components/workflow-app/components/workflow-header/features-trigger', () => ({
  default: () => null,
}))
vi.mock('@/app/components/workflow/header', () => ({
  default: ({ normal }: { normal: { runAndHistoryProps: { showPreviewButton: boolean } } }) => (
    <div>{normal.runAndHistoryProps.showPreviewButton ? 'native-preview' : 'managed-preview'}</div>
  ),
}))

it('keeps native preview for unmanaged apps and uses managed preview for customer apps', () => {
  const result = render(<WorkflowHeader />)
  expect(screen.getByText('managed-preview')).toBeInTheDocument()
  managed.value = false
  result.unmount()
  render(<WorkflowHeader />)
  expect(screen.getByText('native-preview')).toBeInTheDocument()
})

it('links the closed managed strip back to its application', async () => {
  const { WorkflowManagedStrip } = await import('@/app/components/aiops-workflow-managed')
  render(
    <WorkflowManagedStrip
      status={{
        managed: true,
        app_id: 'a/b',
        platform: false,
        published_prompt: '',
        published_tools: [],
        model: '',
        profile: '',
        model_options: {},
        route_revision: 0,
        published: false,
      }}
      save={vi.fn()}
      sync={vi.fn()}
      nodes={[]}
      updateNode={vi.fn()}
    />,
  )
  expect(screen.getByRole('link', { name: '返回工作台' })).toHaveAttribute(
    'href',
    '/aiops/studio?app=a%2Fb&entry=consumer',
  )
})
