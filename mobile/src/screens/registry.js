import { IS_OPS } from '../config';
import { translate } from '../i18n';
import ClientLogin from './auth/ClientLogin';
import OpsLogin from './auth/OpsLogin';
import Profile from './common/Profile';
import Kyc from './common/Kyc';
import Notifications from './common/Notifications';
import RateCards from './common/RateCards';
import PickVehicle from './client/PickVehicle';
import ClientHome from './client/ClientHome';
import { SpaceMap, Track } from './client/ClientToday';
import StockStatement from './common/StockStatement';
import { AddStock, Dispatch, Inbound, RegisterStock, ReportProblem, StockLabels } from './client/ClientStock';
import { ChangeBooking, Contract, FeatureRequests, FindSpace, InsuranceClaim, SavedAddresses } from './client/ClientMore';
import { BookEquipment, FreightDetail, Insurance, Invoices, NewFreight, WarehouseDetail } from './client/ClientForms';
import OwnerHome, { NewListing } from './owner/OwnerHome';
import { FacilityHealth, ManageListing, OwnerContract } from './owner/OwnerExtras';
import EquipmentHome, { NewMachine } from './equipment/EquipmentHome';
import { EditMachine, EquipmentEarnings, OperatorType } from './equipment/EquipmentExtras';
import FleetHome, { NewDriver, NewVehicle } from './fleet/FleetHome';
import { FleetMap, FleetMode } from './fleet/FleetExtras';
import DriverHome from './ops/DriverHome';
import InchargeHome from './ops/InchargeHome';
import OperatorHome from './ops/OperatorHome';
import GuardHome from './ops/GuardHome';

// Screens opened on top of the home screen with push(name, props).
export const SCREENS = {
  ClientLogin,
  OpsLogin,
  Profile,
  Kyc,
  Notifications,
  RateCards,
  PickVehicle,
  WarehouseDetail,
  Track,
  SpaceMap,
  NewFreight,
  FreightDetail,
  BookEquipment,
  Insurance,
  Invoices,
  AddStock,
  RegisterStock,
  StockStatement,
  StockLabels,
  ReportProblem,
  Inbound,
  Dispatch,
  Contract,
  FindSpace,
  SavedAddresses,
  FeatureRequests,
  ChangeBooking,
  InsuranceClaim,
  NewListing,
  ManageListing,
  OwnerContract,
  FacilityHealth,
  NewMachine,
  EditMachine,
  EquipmentEarnings,
  OperatorType,
  NewVehicle,
  NewDriver,
  FleetMap,
  FleetMode,
};

/** Which home screen a signed-in person sees, per app. null = not supported in this app. */
export function homeFor(session) {
  const role = session.user && session.user.user_role;
  if (IS_OPS) {
    if (session.kind === 'driver') return DriverHome;
    if (session.kind === 'operator') return OperatorHome;
    if (session.kind === 'guard') return GuardHome;
    if (role === 'warehouse_incharge') return InchargeHome;
    return null;
  }
  if (session.kind !== 'user') return null;
  return {
    commercial_client: ClientHome,
    property_owner: OwnerHome,
    equipment_owner: EquipmentHome,
    fleet_partner: FleetHome,
  }[role] || null;
}

export function roleLabel(session, lang) {
  const role = session.user && session.user.user_role;
  if (session.kind === 'driver') return translate(lang, 'driver').toUpperCase();
  if (session.kind === 'operator') return translate(lang, 'operator').toUpperCase();
  if (session.kind === 'guard') return translate(lang, 'guard').toUpperCase();
  if (role === 'warehouse_incharge') return translate(lang, 'incharge').toUpperCase();
  const short = { commercial_client: 'CLIENT', property_owner: 'PROPERTY OWNER', equipment_owner: 'EQUIPMENT OWNER', fleet_partner: 'FLEET PARTNER' };
  return short[role] || String(role || '').toUpperCase();
}
