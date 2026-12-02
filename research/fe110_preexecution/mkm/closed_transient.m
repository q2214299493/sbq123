function closed_transient(input_file, out)
% Integrate the closed six-state generator with MATLAB's own stiff solver.
% Input coefficients use the CATKINAS preview encoding, with no seconds calibration.
assert(~isfolder(out), 'Select a new output directory');
mkdir(out);
raw = fileread(input_file);
names = ["COplus4H", "CplusOplus4H", "HCOplus3H", "CHplusOplus3H", "COHplus3H", "CplusOHplus3H"];
edges = ["A", "B1", "B2", "C1", "C2"];
tokens = regexp(raw, '(?m)^\((\d+)\): (\w+)# <-> (\w+)# \[([\d.eE+-]+) ([\d.eE+-]+)\]', 'tokens');
assert(numel(tokens)==5 && contains(raw,'T = 600;') && contains(raw,'BarrierMode = -2;'));
kBT = 8.617333262145e-5 * 600;
freq = 1.380649e-23 * 600 / 6.62607015e-34;
lhs = zeros(5,1); rhs = lhs; kf = lhs; kr = lhs; Q = zeros(6);
for e = 1:5
    t = tokens{e};
    assert(str2double(t{1}) == e);
    lhs(e) = find(names==t{2}); rhs(e) = find(names==t{3});
    Ea = str2double(t{4}); Er = str2double(t{5});
    kf(e) = freq*exp(-Ea/kBT);
    kr(e) = freq*exp(-(Ea-Er)/kBT);
    i = lhs(e); j = rhs(e);
    Q(j,i) = Q(j,i)+kf(e); Q(i,i) = Q(i,i)-kf(e);
    Q(i,j) = Q(i,j)+kr(e); Q(j,j) = Q(j,j)-kr(e);
end
states = zeros(6,1);
for j=1:6
    tag = "Q_"+names(j)+"_INIT = ";
    val = regexp(raw,char(tag+"([0-9.eE+-]+);"),'tokens','once');
    assert(~isempty(val)); states(j)=str2double(val{1});
end
assert(isequal(states,[1;0;0;0;0;0]) && contains(raw,'Q_v_INIT = 0;'));
% Per-state counts in order CO, C, O, HCO, COH, CH, OH, H.
counts = [1 0 0 0 0 0 0 4; 0 1 1 0 0 0 0 4; 0 0 0 1 0 0 0 3; ...
          0 0 1 0 0 1 0 3; 0 0 0 0 1 0 0 3; 0 1 0 0 0 0 1 3];
atoms = [1 1 0;1 0 0;0 1 0;1 1 1;1 1 1;1 0 1;0 1 1;0 0 1];
assert(isequal(counts*atoms,repmat([1 1 4],6,1)));
grid = unique([0; logspace(-9,log10(400),200)'; 1;3;10;40;80;160;240;400]);
opt = odeset('AbsTol',1e-21,'RelTol',1e-9,'Jacobian',Q);
[u,p] = ode15s(@(~,x) Q*x,grid,states,opt);
[tightTime,tight] = ode15s(@(~,x) Q*x,grid,states,odeset(opt,'AbsTol',1e-23,'RelTol',1e-11));
assert(isequal(u,tightTime) && min(p,[],'all')>=-1e-11);
err = max(abs(p-tight),[],'all');
theta = p*counts/16;
conservation = max(abs(theta*atoms-[1 1 4]/16),[],'all');
assert(err < 1e-7 && conservation < 1e-9 && max(abs(sum(p,2)-1))<1e-9);
f = p(:,lhs).*kf'/16;
r = p(:,rhs).*kr'/16;
outtable = [table(u),array2table(p,'VariableNames',"patch_"+names),...
            array2table(theta,'VariableNames',"theta_"+["CO","C","O","HCO","COH","CH","OH","H"]),...
            array2table(f,'VariableNames',"Jforward_"+edges),array2table(r,'VariableNames',"Jreverse_"+edges)];
outtable.Jcleave_net = sum(f(:,[1 3 5])-r(:,[1 3 5]),2);
% First-passage calculation on the same generator, returning to CO restarts the trial.
w=[kf(1), kf(2)*kf(3)/(kr(2)+kf(3)), kf(4)*kf(5)/(kr(4)+kf(5))];
first=w/sum(w);
writetable(outtable,fullfile(out,'closed_transient.csv'));
% Match event counts over a finite bin, including reverse events and recrossing.
C = zeros(10,6);
for e=1:5
    C(e,lhs(e)) = kf(e)/16;
    C(e+5,rhs(e)) = kr(e)/16;
end
aug=[Q,zeros(6,10);C,zeros(10)];
windows=[0;1;3;10;40;80;160;240];
[~,integrated]=ode15s(@(~,x) aug*x,windows,[states;zeros(10,1)],...
                       odeset('Jacobian',aug,'AbsTol',1e-21,'RelTol',1e-10));
F=diff(integrated(:,7:16))./diff(windows);
ind=ismember(u,windows);
assert(max(abs(p(ind,:)-integrated(:,1:6)),[],'all')<1e-7);
intervals=[table(windows(1:end-1),windows(2:end),'VariableNames',{'u_start','u_end'}),...
           array2table(F(:,1:5),'VariableNames',"Jforward_"+edges),...
           array2table(F(:,6:10),'VariableNames',"Jreverse_"+edges)];
intervals.Jcleave_net=sum(F(:,[1 3 5])-F(:,[6 8 10]),2);
writetable(intervals,fullfile(out,'window_flux.csv'));
save(fullfile(out,'closed_transient.mat'),'Q','u','p','first','f','r','kf','kr','opt','err','conservation');
fprintf('solver=MATLAB ode15s version=%s tolerance_difference=%.9g atom_balance=%.9g A=%.12g B=%.12g C=%.12g\n',version,err,conservation,first);
end
