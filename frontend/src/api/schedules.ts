import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, done, unwrap, type ScheduleInput } from './client'

/** « chaque lundi, refais le point » : the person's scheduled questions. */
export function useSchedules() {
  return useQuery({ queryKey: ['schedules'], queryFn: () => unwrap(api.GET('/api/v1/schedules')) })
}

/** The answers one schedule made; read when its card is opened. */
export function useScheduleRuns(id: string) {
  return useQuery({
    queryKey: ['schedule-runs', id],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/schedules/{schedule_id}/runs', {
          params: { path: { schedule_id: id } },
        }),
      ),
  })
}

function useInvalidate() {
  const client = useQueryClient()
  return () => {
    void client.invalidateQueries({ queryKey: ['schedules'] })
    void client.invalidateQueries({ queryKey: ['schedule-runs'] })
  }
}

export function useCreateSchedule() {
  const done_ = useInvalidate()
  return useMutation({
    mutationFn: (body: ScheduleInput) => unwrap(api.POST('/api/v1/schedules', { body })),
    onSuccess: done_,
  })
}

/** Pause (`active: false`) or resume a schedule. */
export function useUpdateSchedule() {
  const done_ = useInvalidate()
  return useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) =>
      unwrap(
        api.PATCH('/api/v1/schedules/{schedule_id}', {
          params: { path: { schedule_id: id } },
          body: { active },
        }),
      ),
    onSuccess: done_,
  })
}

export function useDeleteSchedule() {
  const done_ = useInvalidate()
  return useMutation({
    mutationFn: (id: string) =>
      done(
        api.DELETE('/api/v1/schedules/{schedule_id}', { params: { path: { schedule_id: id } } }),
      ),
    onSuccess: done_,
  })
}
