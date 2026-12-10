import { useRef, type ReactNode } from 'react'
import {
  closestCenter, DndContext, KeyboardSensor, PointerSensor, useSensor, useSensors,
  type DragEndEvent, type Modifier,
} from '@dnd-kit/core'
import {
  arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useMutation } from '@tanstack/react-query'
import { GripVertical } from 'lucide-react'
import { clsx } from 'clsx'
import { useT } from '@/hooks/useT'

const vertical: Modifier = ({ transform }) => ({ ...transform, x: 0 })

interface Props<T> {
  items: T[]
  label: (item: T) => string
  /** Rules keep the full priority order even when only one set is visible. */
  order?: number[]
  disabledReason?: string
  onReorder: (ids: number[]) => Promise<void>
  children: (item: T, handle: ReactNode) => ReactNode
}

function Row({ id, label, disabled, children }: {
  id: number
  label: string
  disabled?: string
  children: (handle: ReactNode) => ReactNode
}) {
  const t = useT()
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id, disabled: !!disabled, transition: { duration: 180, easing: 'ease-out' } })
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Translate.toString(transform), transition }}
      className={clsx('min-w-0 motion-reduce:transition-none!', isDragging &&
        'relative z-20 select-none rounded-xl bg-gray-900 shadow-xl ring-2 ring-brand-500')}
      data-dragging={isDragging || undefined}
    >
      {children(
        <button
          type="button" ref={setActivatorNodeRef} {...attributes} {...listeners}
          aria-label={t(`Move ${label}`, `Переместить: ${label}`)}
          title={disabled || t('Drag to reorder or use Space and arrow keys', 'Перетащите или используйте пробел и стрелки')}
          disabled={!!disabled}
          className={clsx('flex h-11 w-9 shrink-0 items-center justify-center rounded-lg sm:h-9 sm:w-7',
            'text-gray-400 focus-visible:outline-2 focus-visible:outline-brand-500',
            disabled ? 'cursor-not-allowed opacity-40' : 'touch-none select-none cursor-grab active:cursor-grabbing hover:bg-brand-50 hover:text-brand-700 dark:hover:bg-brand-600/20 dark:hover:text-brand-300',
            isDragging && 'bg-brand-50 text-brand-700 dark:bg-brand-600/20 dark:text-brand-300')}
        >
          <GripVertical className="size-5 sm:size-4" aria-hidden="true" />
        </button>
      )}
    </div>
  )
}

export function ReorderList<T extends { id: number }>({ items, order, label, disabledReason, onReorder, children }: Props<T>) {
  const t = useT()
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )
  const ids = items.map(item => item.id)
  const full = order ?? ids
  const snapshot = JSON.stringify([ids, full])
  const started = useRef<string | null>(null)
  const save = useMutation({
    mutationFn: ({ next }: { next: number[]; from: number; to: number; snapshot: string }) => onReorder(next),
  })
  // Keep the new order visible until the authoritative refetch finishes.
  const pending = save.isPending && save.variables.snapshot === snapshot ? save.variables : null
  const rows = pending ? arrayMove(items, pending.from, pending.to) : items
  const blocked = disabledReason || (save.isPending ? t('Saving order…', 'Сохранение порядка…') : undefined)

  function drop({ active, over }: DragEndEvent) {
    const unchanged = started.current === snapshot
    started.current = null
    if (!unchanged || blocked || !over || active.id === over.id) return
    const from = ids.indexOf(Number(active.id))
    const to = ids.indexOf(Number(over.id))
    const a = full.indexOf(Number(active.id))
    const b = full.indexOf(Number(over.id))
    if (Math.min(from, to, a, b) < 0) return
    save.mutate({ next: arrayMove(full, a, b), from, to, snapshot })
  }

  if (items.length < 2) return <>{items.map(item => <div key={item.id}>{children(item, null)}</div>)}</>
  return (
    <DndContext
      sensors={sensors} modifiers={[vertical]} collisionDetection={closestCenter}
      accessibility={{ screenReaderInstructions: { draggable: t(
        'Press Space to start, use the up and down arrows to move, Space to drop or Escape to cancel.',
        'Пробел — взять строку, стрелки вверх и вниз — переместить, пробел — сохранить, Escape — отменить.',
      ) } }}
      onDragStart={() => { started.current = snapshot }}
      onDragCancel={() => { started.current = null }}
      onDragEnd={drop}
    >
      <SortableContext items={rows.map(item => item.id)} strategy={verticalListSortingStrategy}>
        {rows.map(item => (
          <Row key={item.id} id={item.id} label={label(item)} disabled={blocked}>
            {handle => children(item, handle)}
          </Row>
        ))}
      </SortableContext>
    </DndContext>
  )
}
