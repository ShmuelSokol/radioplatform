import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useLocation } from 'react-router-dom';
import { getEmergencyActive } from '../../api/emergency';
import { useAuth } from '../../hooks/useAuth';
import { siteSocketOpen } from '../../lib/appUpdate';

/** A red bar on every staff page while an emergency alert is on the air somewhere, so a
 * host or operator knows why the station is not playing what they expect. */
export default function EmergencyBanner() {
  const { pathname } = useLocation();
  const { user } = useAuth();
  const staff = !!user && user.role !== 'sponsor' && pathname.startsWith('/admin');
  const { data, refetch } = useQuery({
    queryKey: ['emergency-active'],
    queryFn: getEmergencyActive,
    enabled: staff,
    // The socket below is what makes it show at once. While it is open this only makes
    // sure; with it down the banner is asked for every 5 s as before. It was every 5 s
    // from every open staff tab whatever the socket did: 17,000 requests a day a tab.
    refetchInterval: () => (siteSocketOpen() ? 60_000 : 5_000),
    // In a window that is not in front too: an alert must be there when it is looked at
    refetchIntervalInBackground: true,
    retry: false,
  });
  // Pushed over the site socket the moment an alert is sent, starts or ends (polling alone
  // showed the banner 6 s after Send in the live test)
  useEffect(() => {
    if (!staff) return;
    const again = () => { void refetch(); };
    window.addEventListener('kbr-emergency-changed', again);
    return () => window.removeEventListener('kbr-emergency-changed', again);
  }, [staff, refetch]);
  const count = Object.keys(data?.on_air ?? {}).length;
  if (!staff || count === 0 || pathname === '/admin/emergency') return null;
  return (
    <div role="alert" data-testid="emergency-banner" className="bg-red-700 px-4 py-1.5 text-center text-[13px] font-bold text-white">
      EMERGENCY ALERT ON AIR{count > 1 ? ` on ${count} stations` : ''}. Programming carries on when it ends.{' '}
      <Link to="/admin/emergency" className="underline">Details</Link>
    </div>
  );
}
