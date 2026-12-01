import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { listAllStations, createStation, updateStation, deleteStation } from '../api/stations';
import type { Station } from '../types';

export function useStations() {
  return useQuery({
    queryKey: ['stations'],
    queryFn: () => listAllStations(),
  });
}

export function useCreateStation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (data: Partial<Station>) => createStation(data),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['stations'] }),
  });
}

export function useUpdateStation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, data }: { id: string; data: Partial<Station> }) => updateStation(id, data),
    // The change shows at once. The screen used to wait for the server and a fresh list:
    // a tick box (Protected) stayed as it was meanwhile, so a second quick press sent the
    // first value again and the box ended up on.
    onMutate: async ({ id, data }) => {
      await queryClient.cancelQueries({ queryKey: ['stations'] });
      const previous = queryClient.getQueryData<{ stations?: Station[] }>(['stations']);
      if (previous?.stations) {
        queryClient.setQueryData(['stations'], {
          ...previous,
          stations: previous.stations.map((st) => (st.id === id ? { ...st, ...data } : st)),
        });
      }
      return { previous };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.previous) queryClient.setQueryData(['stations'], ctx.previous);
    },
    onSettled: () => {
      if (queryClient.isMutating({ mutationKey: ['stations', 'update'] }) <= 1) {
        queryClient.invalidateQueries({ queryKey: ['stations'] });
      }
    },
    mutationKey: ['stations', 'update'],
    // One at a time, in the order pressed
    scope: { id: 'stations-update' },
  });
}

export function useDeleteStation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteStation(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['stations'] }),
  });
}
